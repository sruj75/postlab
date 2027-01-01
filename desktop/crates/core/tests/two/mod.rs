//! Whole PostLabs on this Mac, each with a home of its own, the real engine, link and iroh. The
//! power is pretend, and in a `tiny` one also the models (tiny.py). `POSTLAB_TEST_PYTHON` is another
//! Python with PostLab in it.
#![allow(dead_code)]

use std::path::{Path, PathBuf};
use std::process::{Child, Stdio};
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
    /// Where its scripts connect, if it isn't the one where they look by themselves.
    port: Option<u16>,
}

/// The package's, as in the app: a Mac with another one gets no run.
fn version() -> String {
    let about = include_str!("../../../../../python/pyproject.toml");
    let line = about.lines().find_map(|line| line.strip_prefix("version = ")).unwrap();
    line.trim_matches('"').into()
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

/// `scripts`: whether it listens where scripts look by themselves. Only one on a Mac can.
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
    let free = || std::net::TcpListener::bind("127.0.0.1:0").unwrap().local_addr().unwrap().port();
    let port = (!scripts).then(free);
    let logs = dir.0.clone();
    let command = move |module: &str, args: Vec<String>| {
        let mut command = launcher.command(module, &args, Some(logs.join(format!("{module}.log"))));
        let its = match module {
            "postlab.engine" => Some(0), // the installed PostLab may have 8790
            "postlab.gateway" => port,
            _ => None,
        };
        if let Some(its) = its {
            let at = command.args.iter().position(|arg| arg == "--port").unwrap() + 1;
            command.args[at] = its.to_string();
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
        package: project.clone(),
        version: version(),
        link_page: "https://example.test/connect/".into(),
        device: Arc::new(|| Some("Srujan's Air".into())),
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
    PostLab { app, seen, power, spare, runner, dir, python, env, port }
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

/// What the user does in a terminal.
pub fn terminal(who: &PostLab, folder: &Path, args: &[&str]) -> std::process::Command {
    let mut command = std::process::Command::new(&who.python);
    command.args(args).current_dir(folder).env_clear().envs(&who.env);
    if let Some(port) = who.port {
        let about = std::fs::read(AppPaths::new(&who.dir.0).support.join("scripts.json")).unwrap();
        let about: serde_json::Value = serde_json::from_slice(&about).unwrap();
        command.env("TINKER_BASE_URL", format!("http://127.0.0.1:{port}"));
        command.env("TINKER_API_KEY", about["key"].as_str().unwrap());
    }
    command
}

/// Questions with answers, one per line.
pub fn chats() -> Vec<String> {
    let chats = include_str!("../../../../../spec/fixtures/pirate_toy.jsonl");
    let row = |line: &str| {
        let chat: serde_json::Value = serde_json::from_str(line).unwrap();
        let says = |i: usize| chat["messages"][i]["content"].clone();
        serde_json::json!({"prompt": says(0), "completion": says(1)}).to_string()
    };
    chats.lines().filter(|line| line.matches("\"role\"").count() == 2).map(row).collect()
}

/// A folder with chats and the scripts to begin with, once scripts can use PostLab.
pub fn mine(who: &PostLab) -> PathBuf {
    within(120, "scripts can connect", || shown!(who, App).is_some_and(|app| app.scripts.ready));
    let folder = who.dir.join("mine");
    std::fs::create_dir_all(&folder).unwrap();
    std::fs::write(folder.join("my-chats.jsonl"), chats().join("\n")).unwrap();
    let examples = Path::new(env!("CARGO_MANIFEST_DIR")).join("../../../examples");
    for script in ["chat.py", "maths.py"] {
        std::fs::copy(examples.join(script), folder.join(script)).unwrap();
    }
    folder
}

/// `postlab start` with this script. What it says goes to `said.txt`, and it's back once the run is open.
pub fn start(who: &PostLab, folder: &Path, script: &[&str]) -> Child {
    let open = || shown!(who, Job).flatten().map(|job| job.id);
    let before = open();
    let said = std::fs::File::create(folder.join("said.txt")).unwrap();
    let args = [&["-m", "postlab.cli", "start"], script].concat();
    let mut command = terminal(who, folder, &args);
    command.env("PYTHONUNBUFFERED", "1").stdout(said.try_clone().unwrap()).stderr(said).stdin(Stdio::null());
    let mut child = command.spawn().unwrap();
    within(200, "the script's run is open", || {
        open().is_some_and(|id| Some(id) != before) || child.try_wait().unwrap().is_some_and(|code| !code.success())
    });
    child
}

/// The last lines a script said.
pub fn said(folder: &Path) -> String {
    let text = std::fs::read_to_string(folder.join("said.txt")).unwrap_or_default();
    text.lines().rev().take(25).collect::<Vec<_>>().into_iter().rev().collect::<Vec<_>>().join("\n")
}

/// Until the script and its run are through, and both went well.
pub fn ends_well(who: &PostLab, folder: &Path, mut script: Child, seconds: u64) -> JobView {
    let mut code = None;
    within(seconds, "the script is through", || {
        code = script.try_wait().unwrap();
        code.is_some()
    });
    assert!(code.unwrap().success(), "{}", said(folder));
    within(120, "its run is over", || !who.job().running);
    let job = who.job();
    assert!(job.done && job.is_code, "{} {:?} {:?}\n{}", job.status, job.failure, job.notes, said(folder));
    job
}

/// `chat.py`, with a small adapter: the free relay, if there's no direct way, brings about 0.1 MB a second.
pub fn learn_chats(who: &PostLab, folder: &Path, steps: u32) -> Child {
    let steps = steps.to_string();
    start(who, folder, &["chat.py", "my-chats.jsonl", "--steps", &steps, "--save-every", "4", "--rank", "2"])
}

pub fn within(seconds: u64, what: &str, condition: impl FnMut() -> bool) {
    wait_up_to(Duration::from_secs(seconds), what, condition);
}

/// Asha's Mac and the user's, connected.
pub fn two() -> (PostLab, PostLab) {
    let (host, renter) = (open(false), open(true));
    host.app.connections().set_name("Asha").unwrap();
    renter.app.connections().set_name("You").unwrap();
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
