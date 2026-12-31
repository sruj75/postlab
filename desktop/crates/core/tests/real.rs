//! Against the real Python engine, link and what the app starts: what fakes can't tell. Slow, and the second
//! needs the internet: `cargo test -p postlab-core --test real -- --ignored`.

mod common;

use std::path::{Path, PathBuf};
use std::sync::Arc;
use std::time::Duration;

use common::*;
use postlab_core::connections::TheirMac;
use postlab_core::events::{EngineEvent, ProgressEvent};
use postlab_core::helpers::Helpers;
use postlab_core::hosts::Hosts;
use postlab_core::identity::Key;
use postlab_core::jobs::{Finished, Job, Jobs};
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

/// Over iroh and its public relays: connect, train as the self-test does (the link is killed halfway), Try it, Finish.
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
    let hosts = Hosts::new(settings, links.clone(), unwatched());
    links.start();
    let id = endpoint_id.parse().unwrap();
    let mac = TheirMac { id, uses: id, owner: "Asha".into() };
    hosts.follow_connections(&[mac]);
    let id = hosts.all()[0].id.clone();
    within(30, "it's linked", &mut || hosts.connection(&id).is_some());
    let host = hosts.connection(&id).unwrap();

    let jobs = Jobs::new(helpers.clone(), dir.join("jobs"), unwatched());
    let base_model = MODELS[0].id.to_string();
    let (job_id, folder) = ("j_real", dir.join("jobs/j_real"));
    let key_file = keyfile::write(&host.key, &helpers.run_dir).unwrap().display().to_string();
    let (data, out) = (project().join("src/postlab/app/data/pirate_toy.jsonl"), folder.display().to_string());
    let url = host.base_url();
    let args = [
        &["--host", url.as_str(), "--key-file", &key_file, "--data", data.to_str().unwrap()][..],
        &["--base-model", &base_model, "--steps", "6", "--out", &out, "--job-id", job_id][..],
    ];
    let args = args.concat().into_iter().map(String::from).collect();
    let training = helpers.runner.start((helpers.command)("postlab.app.selftest", args)).unwrap();
    let first = link_helpers.runner.pids()[0];
    for event in training.filter_map(|line| ProgressEvent::parse(&line)) {
        if matches!(&event, ProgressEvent::Step(step) if step.step == 1) {
            unsafe { libc::kill(first as i32, libc::SIGKILL) };
        }
    }
    within(30, "a new link", &mut || link_helpers.runner.pids().first().is_some_and(|pid| *pid != first));
    let job = Job::replay(&folder).unwrap();
    let done = job.done.clone().unwrap_or_else(|| panic!("{:?}", job.phase));
    let steps: Vec<_> = job.points.iter().map(|p| p.step).collect();
    assert_eq!((steps, job.resumed_from), ((1..=6).collect(), None));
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

    assert_eq!(jobs.finish(job_id, &target), Finished::Deleted);
    assert_eq!(jobs.finish(job_id, &target), Finished::AlreadyGone); // twice is fine
    links.stop();
    assert!(link_helpers.runner.pids().is_empty());
    helpers.runner.stop_all(Duration::from_secs(3));
}
