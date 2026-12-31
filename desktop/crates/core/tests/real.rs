//! Against the real Python engine and link: what fakes can't tell. Slow, and the second needs the internet:
//! `cargo test -p postlab-core --test real -- --ignored`.

mod common;

use std::path::{Path, PathBuf};
use std::sync::Arc;
use std::time::Duration;

use common::*;
use postlab_core::connections::TheirMac;
use postlab_core::events::EngineEvent;
use postlab_core::helpers::Helpers;
use postlab_core::hosts::Hosts;
use postlab_core::identity::Key;
use postlab_core::keyfile;
use postlab_core::launcher::{Mode, PythonLauncher};
use postlab_core::link::Links;
use postlab_core::process::{ProcessRunner, Running};
use postlab_core::secrets::MemorySecrets;
use postlab_core::settings::{Settings, SettingsData};
use postlab_core::sharing::{EngineClient, LocalEngine, StopReason};

fn project() -> PathBuf {
    Path::new(env!("CARGO_MANIFEST_DIR")).join("../../../python").canonicalize().unwrap()
}

/// The environment's own Python (`POSTLAB_TEST_PYTHON` is another), not `uv run`, so killing a helper kills Python (as in the app).
fn helpers(dir: &TempDir) -> Helpers {
    let python =
        std::env::var("POSTLAB_TEST_PYTHON").map_or_else(|_| project().join(".venv/bin/python"), PathBuf::from);
    let mode = Mode::Runtime { python };
    let launcher = PythonLauncher { mode, parent_pid: std::process::id(), base_env: std::env::vars().collect() };
    let logs = dir.0.clone();
    Helpers {
        runner: ProcessRunner::new(Duration::from_secs(3)),
        command: Arc::new(move |module, args| {
            launcher.command(module, &args, Some(logs.join(format!("{module}.log"))))
        }),
        run_dir: dir.join("run"),
    }
}

/// Starts an engine on a port of its own; it's stopped when the returned child is dropped.
fn engine(helpers: &Helpers, args: &[&str], key: &str) -> Running {
    let key_file = keyfile::write(key, &helpers.run_dir).unwrap().display().to_string();
    let args = [&["--key-file", &key_file, "--port", "0"], args].concat();
    let command = (helpers.command)("postlab.engine", args.into_iter().map(String::from).collect());
    helpers.runner.start(command).unwrap()
}

#[test]
#[ignore = "runs the real engine"]
fn stop_job_agrees_with_the_engine() {
    let dir = TempDir::new();
    let helpers = helpers(&dir);
    let key = keyfile::generate();
    let mut engine = engine(&helpers, &[], &key);
    let port = engine
        .find_map(|line| match EngineEvent::parse(&line) {
            Some(EngineEvent::Ready { port }) => Some(port),
            _ => None,
        })
        .expect("the engine is ready");
    // Stop job's request is understood: an unknown session is a 404, which counts as done.
    assert_eq!(LocalEngine.delete_session("s_000000000000", &key, port, StopReason::StoppedByHost), Ok(()));
    drop(engine);
    wait_up_to(Duration::from_secs(10), "the engine is gone", || helpers.runner.pids().is_empty());
}

/// Over iroh and its public relays. A run that's under way keeps its address.
#[test]
#[ignore = "runs the real engine, and needs the internet"]
fn a_killed_link_leads_to_the_mac_again() {
    let dir = TempDir::new();
    let helpers = helpers(&dir);
    let key = keyfile::generate();
    let identity = keyfile::write(&keyfile::generate(), &helpers.run_dir).unwrap().display().to_string();
    let mut engine = engine(&helpers, &["--identity-file", &identity, "--connections"], &key);
    let mut port = 0;
    let endpoint_id = engine
        .find_map(|line| match EngineEvent::parse(&line) {
            Some(EngineEvent::Ready { port: its }) => {
                port = its;
                None
            }
            Some(EngineEvent::Network { endpoint_id, online: true, .. }) => Some(endpoint_id),
            _ => None,
        })
        .expect("the engine gets online");
    std::thread::spawn(move || engine.for_each(drop)); // keeps its output flowing
    let within = |seconds, what: &str, condition: &mut dyn FnMut() -> bool| {
        wait_up_to(Duration::from_secs(seconds), what, condition);
    };

    let link_helpers = Helpers { runner: ProcessRunner::new(Duration::from_secs(3)), ..helpers.clone() };
    let secrets = Arc::new(MemorySecrets::default());
    let me = Key::kept(&*secrets, postlab_core::link::IDENTITY_ACCOUNT).unwrap().id().to_string();
    LocalEngine.set_people(&[(me, "f".repeat(64))].into(), &key, port).unwrap();
    let links = Arc::new(Links::new(link_helpers.clone(), secrets.clone(), unwatched()));
    let settings = Settings::in_memory(SettingsData::default());
    let hosts = Hosts::new(settings, links.clone(), unwatched());
    links.start();
    let id = endpoint_id.parse().unwrap();
    let mac = TheirMac { id, uses: id, owner: "Asha".into() };
    hosts.follow_connections(&[mac]);
    let id = hosts.all()[0].id.clone();
    within(30, "it's linked", &mut || hosts.connection(&id).is_some());
    let host = hosts.connection(&id).unwrap();

    let answers = || LocalEngine.delete_session("s_000000000000", &host.key, host.port, StopReason::StoppedByHost);
    assert_eq!(answers(), Ok(()));
    let first = link_helpers.runner.pids()[0];
    unsafe { libc::kill(first as i32, libc::SIGKILL) };
    within(30, "a new link", &mut || link_helpers.runner.pids().first().is_some_and(|pid| *pid != first));
    within(30, "it leads there again", &mut || answers().is_ok());
    assert_eq!(hosts.connection(&id), Some(host.clone())); // the same port as before

    links.stop();
    assert!(link_helpers.runner.pids().is_empty());
    helpers.runner.stop_all(Duration::from_secs(3));
}
