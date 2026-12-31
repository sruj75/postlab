//! Whole PostLabs on this Mac, each with a home of its own, the real engine, link and iroh. The
//! power is pretend, and in a `tiny` one also the models (tiny.py). `POSTLAB_TEST_PYTHON` is another
//! Python with PostLab in it.
#![allow(dead_code)]

use std::path::{Path, PathBuf};
use std::sync::{Arc, Mutex};
use std::time::Duration;

use postlab_core::app::{App, Config, SetupConfig};
use postlab_core::helpers::Helpers;
use postlab_core::launcher::{Env, Mode, PythonLauncher};
use postlab_core::paths::AppPaths;
use postlab_core::power::PowerState;
use postlab_core::process::ProcessRunner;
use postlab_core::secrets::MemorySecrets;
use postlab_core::settings::{Page, Settings, SettingsData};
use postlab_core::sharing::LocalEngine;
use postlab_core::view::*;

use crate::common::*;

pub struct PostLab {
    pub app: App,
    pub seen: Arc<Mutex<Vec<Part>>>,
    pub power: Arc<FakePower>,
    pub spare: Arc<FakeSpare>,
    pub runner: ProcessRunner,
    pub dir: TempDir,
    pub python: PathBuf,
    /// What a terminal on this Mac would have, with this PostLab's home.
    pub env: Env,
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

/// `scripts`: whether it listens where scripts look. Only one on a Mac can.
pub fn open(scripts: bool) -> PostLab {
    open_as(scripts, false)
}

/// One that lends this Mac, with tiny models.
pub fn open_tiny() -> PostLab {
    open_as(false, true)
}

fn open_as(scripts: bool, tiny: bool) -> PostLab {
    let dir = TempDir::new();
    let project = Path::new(env!("CARGO_MANIFEST_DIR")).join("../../../python").canonicalize().unwrap();
    let python = std::env::var("POSTLAB_TEST_PYTHON").map_or_else(|_| project.join(".venv/bin/python"), PathBuf::from);
    let mut base_env: Env = std::env::vars().collect();
    let hub = || format!("{}/.cache/huggingface", std::env::var("HOME").unwrap());
    base_env.entry("HF_HOME".into()).or_insert_with(hub);
    base_env.insert("HOME".into(), dir.0.display().to_string());
    base_env.insert("CFFIXED_USER_HOME".into(), dir.0.display().to_string());
    let env = base_env.clone();
    let launcher =
        PythonLauncher { mode: Mode::Runtime { python: python.clone() }, parent_pid: std::process::id(), base_env };
    let paths = AppPaths::new(&dir.0);
    let unplugged = dir.join("unplugged");
    let engine = if tiny {
        let script = Path::new(env!("CARGO_MANIFEST_DIR")).join("tests/two/tiny.py");
        [script.display().to_string(), unplugged.display().to_string()]
    } else {
        ["-c".into(), engine(&unplugged)]
    };
    let logs = dir.0.clone();
    let command = move |module: &str, args: Vec<String>| {
        let mut command = launcher.command(module, &args, Some(logs.join(format!("{module}.log"))));
        if module == "postlab.engine" || (module == "postlab.gateway" && !scripts) {
            let port = command.args.iter().position(|arg| arg == "--port").unwrap() + 1;
            command.args[port] = "0".into(); // the installed PostLab may have 8790
        }
        if module == "postlab.engine" {
            let run = command.args.iter().position(|arg| arg == "-m").unwrap();
            command.args.splice(run..run + 2, engine.clone());
        }
        command
    };
    let runner = ProcessRunner::new(Duration::from_secs(3));
    let (power, spare) = (FakePower::new(PowerState::Ac, Some(80)), Arc::<FakeSpare>::default());
    let config = Config {
        helpers: Helpers { runner: runner.clone(), command: Arc::new(command), run_dir: paths.run() },
        paths,
        settings: Settings::in_memory(SettingsData { sharing: false, ..SettingsData::default() }),
        keys: Arc::<MemorySecrets>::default(),
        setup: SetupConfig::NotNeeded,
        sample: project.join("src/postlab/recipes/data/pirate_toy.jsonl"),
        package: project.clone(),
        version: "0.5.0".into(),
        link_page: "https://example.test/connect/".into(),
        account: Some("Srujan Rao".into()),
        engine: Arc::new(LocalEngine),
        power: power.clone(),
        sleep: Arc::<FakeSleep>::default(),
        spare: spare.clone(),
        chip: "Apple M2".into(),
        macos: "26.5.2".into(),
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
    PostLab { app, seen, power, spare, runner, dir, python, env }
}

macro_rules! shown {
    ($postlab:expr, $part:ident) => {
        $postlab
            .seen
            .lock()
            .unwrap()
            .iter()
            .find_map(|part| if let postlab_core::view::Part::$part(view) = part { Some(view.clone()) } else { None })
    };
}

impl PostLab {
    pub fn job(&self) -> JobView {
        *shown!(self, Job).flatten().expect("a job is open")
    }

    pub fn share_title(&self) -> &'static str {
        shown!(self, Share).unwrap().title
    }

    /// The engine, which is also what other Macs talk to, stops answering, or answers again.
    pub fn freeze(&self, frozen: bool) {
        let signal = if frozen { libc::SIGSTOP } else { libc::SIGCONT };
        self.runner.pids().iter().for_each(|pid| unsafe { assert_eq!(libc::kill(*pid as i32, signal), 0) });
    }

    /// Its engine is gone at once, with all that it had in memory. Then it isn't shared any more.
    pub fn crash(&self) {
        self.runner.pids().iter().for_each(|pid| unsafe { assert_eq!(libc::kill(*pid as i32, libc::SIGKILL), 0) });
    }

    pub fn unplug(&self, unplugged: bool) {
        let file = self.dir.join("unplugged");
        if unplugged {
            std::fs::write(file, "").unwrap()
        } else {
            std::fs::remove_file(file).unwrap()
        }
        self.power.set(if unplugged { PowerState::Battery } else { PowerState::Ac }, 80);
    }
}

pub fn within(seconds: u64, what: &str, condition: impl FnMut() -> bool) {
    wait_up_to(Duration::from_secs(seconds), what, condition);
}

/// Asha's Mac and the user's, connected.
pub fn two() -> (PostLab, PostLab) {
    let (host, renter) = (open(false), open(true));
    host.app.set_name("Asha").unwrap();
    renter.app.set_name("You").unwrap();
    host.app.show_page(Page::Share);
    host.app.set_sharing(true, true);
    within(60, "the host is reachable", || {
        shown!(host, Share).and_then(|share| share.reach).is_some_and(|reach| reach.text == "Reachable from anywhere")
    });
    renter.app.show_page(Page::Network);
    renter.app.set_sharing(false, true);
    connect(host.app.connections(), renter.app.connections());
    within(60, "the host is available", || {
        shown!(renter, Hosts).is_some_and(|hosts| hosts.iter().any(|h| h.can_take_jobs))
    });
    (host, renter)
}
