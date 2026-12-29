//! Against the real Python engine, link and recipes: what fakes can't tell. Slow, and the second
//! needs the internet: `cargo test -p postlab-core --test real -- --ignored`.

mod common;

use std::path::{Path, PathBuf};
use std::sync::Arc;
use std::time::Duration;

use common::*;
use postlab_core::connections::TheirMac;
use postlab_core::events::EngineEvent;
use postlab_core::helpers::Helpers;
use postlab_core::hosts::{HostConnection, HostProbe, HostStatus, Hosts, HttpProbe};
use postlab_core::identity::Key;
use postlab_core::jobs::{Finished, JobRequest, Jobs, TrainSettings};
use postlab_core::keyfile;
use postlab_core::launcher::{Mode, PythonLauncher};
use postlab_core::link::Links;
use postlab_core::process::{ProcessRunner, Running};
use postlab_core::secrets::MemorySecrets;
use postlab_core::settings::{Settings, SettingsData};
use postlab_core::sharing::{EngineClient, LocalEngine, StopReason};
use postlab_core::tryit::TryItTarget;
use postlab_core::words::MODELS;

fn project() -> PathBuf {
    Path::new(env!("CARGO_MANIFEST_DIR")).join("../../../python").canonicalize().unwrap()
}

/// The environment's own Python, not `uv run`, so killing a helper kills Python (as in the app).
fn helpers(dir: &TempDir) -> Helpers {
    let mode = Mode::Runtime { python: project().join(".venv/bin/python") };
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
fn the_probe_and_stop_job_agree_with_the_engine() {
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
    let status =
        |key: &str| HttpProbe::default().status(&HostConnection { endpoint_id: "f".repeat(64), port, key: key.into() });
    let HostStatus::Online(info) = status(&key) else { panic!("{:?}", status(&key)) };
    assert!(info.chip.starts_with("Apple") && !info.busy && info.max_model_gb > 0.0);
    assert_eq!(status(&keyfile::generate()), HostStatus::Offline("It didn't let this Mac in.".into()));
    // Stop job's request is understood: an unknown session is a 404, which counts as done.
    assert_eq!(LocalEngine.delete_session("s_000000000000", &key, port, StopReason::StoppedByHost), Ok(()));
    drop(engine);
    wait_up_to(Duration::from_secs(10), "the engine is gone", || helpers.runner.pids().is_empty());
    assert!(matches!(status(&key), HostStatus::Offline(_)));
}

/// The whole flow over iroh and its public relays: connect, train (the link is killed
/// mid-job), Try it, Finish.
#[test]
#[ignore = "runs the real engine, and needs the internet"]
fn connect_train_try_and_finish_over_iroh() {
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
    let engine_pid = engine.pid;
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
    let hosts = Hosts::new(settings, secrets, links, Arc::new(HttpProbe::default()), unwatched());
    hosts.connect();
    let mac = TheirMac { id: endpoint_id.parse().unwrap(), owner: "Asha".into(), lending: true };
    hosts.follow_connections(&[mac], Default::default());
    let id = hosts.all()[0].id.clone();
    within(30, "it's linked", &mut || hosts.linked_count() == 1);
    hosts.refresh();
    assert!(hosts.status(&id).unwrap().can_take_jobs(), "{:?}", hosts.status(&id));
    let host_name = hosts.get(&id).unwrap().display_name();
    assert!(hosts.path(&id).is_some() && host_name.starts_with("Asha's Apple"));
    let host = hosts.connection(&id).unwrap();

    let jobs = Jobs::new(helpers.clone(), dir.join("jobs"), unwatched());
    let base_model = MODELS[0].id.to_string();
    let request = JobRequest {
        host: host.clone(),
        host_name,
        dataset: project().join("src/postlab/recipes/data/pirate_toy.jsonl"),
        base_model: base_model.clone(),
        settings: TrainSettings { steps: 6, ..TrainSettings::default() },
    };
    let job_id = jobs.start(&request).unwrap().unwrap();
    within(300, "the first step", &mut || jobs.current().is_none_or(|job| job.current_step() >= 1));
    let first = link_helpers.runner.pids()[0];
    unsafe { libc::kill(first as i32, libc::SIGKILL) };
    within(30, "a new link", &mut || link_helpers.runner.pids().first().is_some_and(|pid| *pid != first));
    let mut saw_download = false;
    within(300, "the job is over", &mut || {
        let current = jobs.current();
        saw_download |= current.as_ref().is_some_and(|job| job.downloaded().is_some());
        current.is_none()
    });
    let job = jobs.job(&job_id).unwrap();
    let done = job.done.clone().unwrap_or_else(|| panic!("{:?}", job.phase));
    let steps: Vec<_> = job.points.iter().map(|p| p.step).collect();
    assert_eq!((steps, job.resumed_from, saw_download), ((1..=6).collect(), None, true));
    assert_eq!(hosts.connection(&id), Some(host.clone())); // the same port as before

    let target = TryItTarget {
        host,
        base_model,
        session_id: done.session_id.unwrap(),
        sampler_path: done.sampler_path.unwrap(),
    };
    let chat = jobs.try_it(target.clone(), unwatched());
    chat.start().unwrap();
    assert!(chat.send("Where be the treasure?") && chat.send("What is the capital of France?"));
    within(120, "both answers", &mut || chat.conversation().exchanges.iter().all(|e| !e.is_waiting()));
    for e in chat.conversation().exchanges {
        let answered = |text: Option<String>| text.is_some_and(|t| !t.is_empty());
        assert!(e.problem.is_none() && answered(e.base.clone()) && answered(e.finetuned.clone()), "{e:?}");
    }
    chat.stop();
    within(10, "the chat helper is gone", &mut || helpers.runner.pids() == [engine_pid]);

    assert_eq!(jobs.finish(&job_id, &target), Finished::Deleted);
    assert!(jobs.meta(&job_id).unwrap().finished_at.is_some());
    hosts.refresh();
    assert!(hosts.status(&id).unwrap().can_take_jobs());
    assert_eq!(jobs.finish(&job_id, &target), Finished::AlreadyGone); // twice is fine
    hosts.disconnect();
    within(10, "the link is gone", &mut || link_helpers.runner.pids().is_empty());
    helpers.runner.stop_all(Duration::from_secs(3));
}
