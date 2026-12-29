//! A friend's Mac that drops off the network and is then unplugged, in the middle of a real job, with
//! the real engine, link, iroh and recipe. The network drop is a frozen engine, and the power is
//! pretend. The job must end as if nothing had happened.
//!
//!     cargo test -p postlab-core --test unplug_real -- --ignored --nocapture
//!
//! Needs the internet. `POSTLAB_TEST_PYTHON` is another Python with PostLab in it.

mod common;

use std::path::{Path, PathBuf};
use std::sync::{Arc, Mutex};
use std::time::{Duration, Instant};

use common::*;
use postlab_core::app::{App, Config, DraftChange, SetupConfig};
use postlab_core::helpers::Helpers;
use postlab_core::hosts::HttpProbe;
use postlab_core::jobs::TrainSettings;
use postlab_core::launcher::{Mode, PythonLauncher};
use postlab_core::paths::AppPaths;
use postlab_core::power::PowerState;
use postlab_core::process::ProcessRunner;
use postlab_core::secrets::MemorySecrets;
use postlab_core::settings::{Page, Settings, SettingsData};
use postlab_core::sharing::LocalEngine;
use postlab_core::view::*;

const STEPS: u32 = 16;

struct PostLab {
    app: App,
    seen: Arc<Mutex<Vec<Part>>>,
    power: Arc<FakePower>,
    runner: ProcessRunner,
    dir: TempDir,
}

/// The real engine, on battery exactly while a file says so.
fn engine(unplugged: &Path) -> String {
    format!(
        "import functools, os, runpy, sys; import postlab.engine.guards as g; \
         g.Guards = functools.partial(g.Guards, on_battery=lambda: os.path.exists({:?})); sys.argv[0] = 'postlab.engine'; \
         runpy.run_module('postlab.engine', run_name='__main__')",
        unplugged.display().to_string()
    )
}

fn open() -> PostLab {
    let dir = TempDir::new();
    let project = Path::new(env!("CARGO_MANIFEST_DIR")).join("../../../python").canonicalize().unwrap();
    let python = std::env::var("POSTLAB_TEST_PYTHON").map_or_else(|_| project.join(".venv/bin/python"), PathBuf::from);
    let mut base_env: postlab_core::launcher::Env = std::env::vars().collect();
    let hub = || format!("{}/.cache/huggingface", std::env::var("HOME").unwrap());
    base_env.entry("HF_HOME".into()).or_insert_with(hub);
    base_env.insert("HOME".into(), dir.0.display().to_string());
    let launcher = PythonLauncher { mode: Mode::Runtime { python }, parent_pid: std::process::id(), base_env };
    let paths = AppPaths::new(&dir.0);
    let (logs, engine) = (dir.0.clone(), engine(&dir.join("unplugged")));
    let command = move |module: &str, args: Vec<String>| {
        let mut command = launcher.command(module, &args, Some(logs.join(format!("{module}.log"))));
        if module == "postlab.engine" {
            let port = command.args.iter().position(|arg| arg == "--port").unwrap() + 1;
            command.args[port] = "0".into(); // the installed PostLab may have 8790
            let run = command.args.iter().position(|arg| arg == "-m").unwrap();
            command.args.splice(run..run + 2, ["-c".into(), engine.clone()]);
        }
        command
    };
    let runner = ProcessRunner::new(Duration::from_secs(3));
    let power = FakePower::new(PowerState::Ac, Some(80));
    let config = Config {
        helpers: Helpers { runner: runner.clone(), command: Arc::new(command), run_dir: paths.run() },
        paths,
        settings: Settings::in_memory(SettingsData::default()),
        keys: Arc::<MemorySecrets>::default(),
        setup: SetupConfig::NotNeeded,
        sample: project.join("src/postlab/recipes/data/pirate_toy.jsonl"),
        package: project.clone(),
        version: "0.5.0".into(),
        probe: Arc::new(HttpProbe::default()),
        list: None,
        engine: Arc::new(LocalEngine),
        power: power.clone(),
        sleep: Arc::<FakeSleep>::default(),
        chip: "Apple M2".into(),
        memory_gb: 8.0,
        held: false,
        login: None,
    };
    let seen = Arc::<Mutex<Vec<Part>>>::default();
    let page = seen.clone();
    let app = App::new(config, move |part| {
        let mut seen = page.lock().unwrap();
        seen.retain(|old| std::mem::discriminant(old) != std::mem::discriminant(&part));
        seen.push(part);
    });
    PostLab { app, seen, power, runner, dir }
}

macro_rules! shown {
    ($postlab:expr, $part:ident) => {
        $postlab
            .seen
            .lock()
            .unwrap()
            .iter()
            .find_map(|part| if let Part::$part(view) = part { Some(view.clone()) } else { None })
    };
}

impl PostLab {
    fn job(&self) -> JobView {
        *shown!(self, Job).flatten().expect("a job is open")
    }

    fn share_title(&self) -> &'static str {
        shown!(self, Share).unwrap().title
    }

    /// The engine, which is also what other Macs talk to, stops answering, or answers again.
    fn freeze(&self, frozen: bool) {
        let signal = if frozen { libc::SIGSTOP } else { libc::SIGCONT };
        self.runner.pids().iter().for_each(|pid| unsafe { assert_eq!(libc::kill(*pid as i32, signal), 0) });
    }

    fn unplug(&self, unplugged: bool) {
        let file = self.dir.join("unplugged");
        if unplugged {
            std::fs::write(file, "").unwrap()
        } else {
            std::fs::remove_file(file).unwrap()
        }
        self.power.set(if unplugged { PowerState::Battery } else { PowerState::Ac }, 80);
    }
}

fn within(seconds: u64, what: &str, condition: impl FnMut() -> bool) {
    wait_up_to(Duration::from_secs(seconds), what, condition);
}

/// The job's losses by step, once it's done and finished.
fn run(host: &PostLab, renter: &PostLab, disturb: bool) -> Vec<(u32, f64)> {
    let start = Instant::now();
    let say = |what: &str| println!("{:6.1} s  {what}", start.elapsed().as_secs_f64());
    renter.app.show_page(Page::NewJob);
    renter.app.use_sample();
    let settings = TrainSettings { steps: STEPS, ..TrainSettings::default() };
    renter.app.change_draft(DraftChange { settings: Some(settings), ..DraftChange::default() });
    within(60, "Train is on", || shown!(renter, Draft).is_some_and(|draft| draft.missing.is_none()));
    renter.app.train();
    within(60, "the job is open", || shown!(renter, Job).flatten().is_some_and(|job| job.running));
    if disturb {
        within(200, "step 3", || renter.job().step >= 3);
        host.freeze(true);
        let frozen = Instant::now();
        within(20, "the renter says it's out of reach", || renter.job().status == "Waiting");
        say(&format!("no answer for {:.1} s: {}", frozen.elapsed().as_secs_f64(), renter.job().notes.concat()));
        assert!(renter.job().notes.concat().contains("Can't reach Studio right now"));
        // Longer than iroh waits (30 s), so the connection breaks and the recipe has to try again.
        std::thread::sleep(Duration::from_secs(35).saturating_sub(frozen.elapsed()));
        host.freeze(false);
        say("it answers again");
        let step = renter.job().step;
        within(40, "it goes on", || renter.job().status == "Training" && renter.job().step > step);
        say("the job goes on");
        assert!(renter.job().notes.is_empty(), "{:?}", renter.job().notes); // nothing was lost
        within(200, "step 12", || renter.job().step >= 12);
        assert_eq!(host.share_title(), "Working on a friend's job");
        host.unplug(true);
        within(30, "the renter says it's waiting", || renter.job().status == "Waiting");
        let note = renter.job().notes.concat();
        say(&format!("unplugged at step {}: {note}", renter.job().step));
        assert!(note.contains("this carries on from step 10 by itself"), "{note}");
        within(10, "the host is paused", || host.share_title() == "Paused: on battery");
        std::thread::sleep(Duration::from_secs(8)); // it has asked at least once by now
        assert_eq!(renter.job().status, "Waiting");
        host.unplug(false);
        say("plugged in");
        within(60, "it carries on", || renter.job().status == "Training");
        say("carries on");
    }
    within(200, "the job is over", || !renter.job().running);
    let job = renter.job();
    assert!(job.done, "{:?}", job.failure);
    assert_eq!(job.notes.iter().any(|note| note.contains("resumed from step 10")), disturb, "{:?}", job.notes);
    within(5, "the host knows it's done", || host.share_title() == "Done: waiting for your friend to finish");
    say(&format!("done: loss {:?} -> {:?}", job.first_loss, job.loss));
    renter.app.finish_job(&job.id);
    within(30, "it's finished", || renter.job().result.is_some_and(|result| result.finished));
    within(5, "the host is free", || host.share_title() == "Ready for a job");
    let sessions = AppPaths::new(&host.dir.0).support.join("host/sessions");
    let left: Vec<_> = std::fs::read_dir(&sessions).unwrap().flatten().map(|entry| entry.file_name()).collect();
    assert!(left.is_empty(), "left on the host: {left:?}");
    job.points
}

#[test]
#[ignore = "runs the real engine twice, and needs the internet"]
fn a_disturbed_job_ends_like_one_that_wasnt() {
    let (host, renter) = (open(), open());
    host.app.begin(Page::Share, true);
    within(60, "the host is reachable", || {
        shown!(host, Share).and_then(|share| share.reach).is_some_and(|reach| reach.text == "Reachable from anywhere")
    });
    renter.app.begin(Page::Hosts, false);
    renter.app.add_host(&host.app.pairing_code().unwrap(), "Studio", None).unwrap();
    within(60, "the host is available", || {
        shown!(renter, Hosts).is_some_and(|hosts| hosts.iter().any(|h| h.can_take_jobs))
    });
    let calm = run(&host, &renter, false);
    let disturbed = run(&host, &renter, true);
    host.app.shut_down();
    renter.app.shut_down();
    println!("not disturbed: {calm:?}\ndisturbed:     {disturbed:?}");
    assert_eq!((calm.len(), disturbed.len()), (STEPS as usize, STEPS as usize));
    // As close as the recipe's own tests ask on the small model. On an M2 there was no difference at all.
    assert!(calm.iter().zip(&disturbed).all(|(a, b)| a.0 == b.0 && (a.1 - b.1).abs() <= 1e-6 * a.1));
}
