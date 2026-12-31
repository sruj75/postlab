//! First-launch setup of Python (SPEC-app-shell: Runtime setup): the bundled `uv` installs Python
//! 3.11, makes an environment, installs the hashed lock plus the `postlab` wheel, and `stamp.json`
//! says for which app. A missing or different stamp runs setup again from the start.

use std::collections::VecDeque;
use std::fs::{self, File, OpenOptions};
use std::io::{self, Read, Write};
use std::path::{Path, PathBuf};
use std::sync::atomic::{AtomicU32, Ordering};
use std::sync::{Arc, Mutex};
use std::thread;
use std::time::Duration;

use serde::{Deserialize, Serialize};
use sha2::{Digest, Sha256};
use time::OffsetDateTime;
use time::format_description::well_known::Rfc3339;

use crate::args;
use crate::files::write_atomic;
use crate::helpers::Changed;
use crate::paths::AppPaths;
use crate::platform;
use crate::process::{Command, ProcessFailure, ProcessRunner};
use crate::sync::LockExt;

/// How many lines of output the failure screen shows.
pub const KEPT_LINES: usize = 50;

/// `runtime/stamp.json`: which app and wheel the environment was made for.
#[derive(Clone, Debug, PartialEq, Eq, Serialize, Deserialize)]
pub struct Stamp {
    pub app_version: String,
    pub wheel_sha256: String,
}

impl Stamp {
    /// None when the file is missing or unreadable: either way, setup runs.
    pub fn read(path: &Path) -> Option<Self> {
        serde_json::from_slice(&fs::read(path).ok()?).ok()
    }

    pub fn write(&self, path: &Path) -> io::Result<()> {
        write_atomic(path, &serde_json::to_vec(self)?)
    }
}

/// Where the runtime lives.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Layout {
    pub root: PathBuf,
}

impl Layout {
    pub fn python(&self) -> PathBuf {
        self.root.join("python")
    }

    pub fn venv(&self) -> PathBuf {
        self.root.join("venv")
    }

    pub fn venv_python(&self) -> PathBuf {
        self.venv().join(platform::VENV_PYTHON)
    }

    pub fn stamp(&self) -> PathBuf {
        self.root.join("stamp.json")
    }

    pub fn requirements(&self) -> PathBuf {
        self.root.join("requirements.txt")
    }

    pub fn is_ready_for(&self, expected: &Stamp) -> bool {
        Stamp::read(&self.stamp()).as_ref() == Some(expected) && platform::is_executable(&self.venv_python())
    }
}

/// What the app ships for setup.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Bundle {
    pub uv: PathBuf,
    pub wheel: PathBuf,
    pub lock: PathBuf,
}

impl Bundle {
    /// `uv`, and `<resources>/python/{postlab-*.whl, requirements.lock}`. None if any is missing.
    pub fn find(uv: PathBuf, resources: &Path) -> Option<Self> {
        let python = resources.join("python");
        let lock = python.join("requirements.lock");
        let is_wheel = |path: &PathBuf| {
            path.file_name()
                .and_then(|name| name.to_str())
                .is_some_and(|name| name.starts_with("postlab-") && name.ends_with(".whl"))
        };
        let mut wheels = fs::read_dir(&python).ok()?.flatten().map(|entry| entry.path()).filter(is_wheel);
        let wheel = wheels.next()?;
        let complete = wheels.next().is_none() && platform::is_executable(&uv) && lock.is_file();
        complete.then_some(Self { uv, wheel, lock })
    }
}

pub fn sha256(path: &Path) -> io::Result<String> {
    let mut file = File::open(path)?;
    let (mut hash, mut buffer) = (Sha256::new(), vec![0; 1 << 20]);
    loop {
        match file.read(&mut buffer)? {
            0 => return Ok(hash.finalize().iter().map(|byte| format!("{byte:02x}")).collect()),
            n => hash.update(&buffer[..n]),
        }
    }
}

type Prepare = Box<dyn Fn() -> io::Result<()> + Send + Sync>;

/// A command, and work done just before it runs.
pub struct Step {
    pub title: String,
    pub command: Command,
    pub prepare: Option<Prepare>,
}

/// The three uv steps. uv gets a clean environment: none of the user's config, our own Python and
/// cache folders, and `--no-bin` so nothing is written to the user's `~/.local/bin`.
pub fn plan(layout: &Layout, bundle: &Bundle, paths: &AppPaths, wheel_sha256: &str) -> Vec<Step> {
    let uv = |mut args: Vec<String>| {
        args.push("--no-progress".into());
        let env = [
            ("HOME", paths.home.display().to_string()),
            ("PATH", "/usr/bin:/bin".into()),
            ("UV_NO_CONFIG", "1".into()),
            ("UV_PYTHON_INSTALL_DIR", layout.python().display().to_string()),
            ("UV_CACHE_DIR", paths.uv_cache.display().to_string()),
        ];
        let env = env.map(|(name, value)| (name.to_string(), value)).into();
        Command { program: bundle.uv.clone(), args, env, merge_stderr: true, ..Command::default() }
    };
    let write_requirements: Prepare = {
        let (bundle, target, sha256) = (bundle.clone(), layout.requirements(), wheel_sha256.to_string());
        Box::new(move || {
            let lock = fs::read_to_string(&bundle.lock)?;
            write_atomic(&target, requirements(&lock, &bundle.wheel, &sha256)?.as_bytes())
        })
    };
    let venv = layout.venv();
    let make_venv = args!["venv", venv.display(), "--python", "3.11", "--managed-python", "--clear"];
    let (python, wanted) = (layout.venv_python(), layout.requirements());
    let install = args!["pip", "install", "--python", python.display(), "--require-hashes", "-r", wanted.display()];
    let step = |title: &str, args, prepare| Step { title: title.into(), command: uv(args), prepare };
    vec![
        step("Install Python 3.11", args!["python", "install", "3.11", "--no-bin"], None),
        step("Create the environment", make_venv, None),
        step("Install PostLab and PyTorch", install, Some(write_requirements)),
    ]
}

/// The lock plus the wheel, itself pinned by hash (`--require-hashes` needs every line hashed).
fn requirements(lock: &str, wheel: &Path, sha256: &str) -> io::Result<String> {
    let wheel = url::Url::from_file_path(wheel).map_err(|()| io::ErrorKind::InvalidInput)?;
    let end = if lock.is_empty() || lock.ends_with('\n') { "" } else { "\n" };
    Ok(format!("{lock}{end}postlab @ {wheel} --hash=sha256:{sha256}\n"))
}

#[derive(Clone, Debug, PartialEq, Eq)]
pub enum Phase {
    Idle,
    Running { step: usize },
    Failed { step: usize, message: String },
    Ready,
}

/// Runs the steps, keeps the last lines for the failure screen, and logs everything.
#[derive(Clone)]
pub struct Setup(Arc<Inner>);

struct Inner {
    runner: ProcessRunner,
    layout: Layout,
    expected: Stamp,
    steps: Vec<Step>,
    log: PathBuf,
    changed: Changed,
    /// A minute; less in tests.
    pace: Duration,
    failures: AtomicU32,
    state: Mutex<(Phase, VecDeque<String>)>,
}

impl Setup {
    pub fn new(
        runner: ProcessRunner,
        layout: Layout,
        expected: Stamp,
        steps: Vec<Step>,
        log: PathBuf,
        changed: Changed,
    ) -> Self {
        Self::with_pace(runner, layout, expected, steps, log, changed, Duration::from_secs(60))
    }

    pub fn with_pace(
        runner: ProcessRunner,
        layout: Layout,
        expected: Stamp,
        steps: Vec<Step>,
        log: PathBuf,
        changed: Changed,
        pace: Duration,
    ) -> Self {
        let phase = if layout.is_ready_for(&expected) { Phase::Ready } else { Phase::Idle };
        let state = Mutex::new((phase, VecDeque::new()));
        Self(Arc::new(Inner {
            runner,
            layout,
            expected,
            steps,
            log,
            changed,
            pace,
            failures: AtomicU32::new(0),
            state,
        }))
    }

    pub fn phase(&self) -> Phase {
        self.0.state.locked().0.clone()
    }

    pub fn recent_lines(&self) -> Vec<String> {
        self.0.state.locked().1.iter().cloned().collect()
    }

    pub fn titles(&self) -> Vec<String> {
        self.0.steps.iter().map(|step| step.title.clone()).collect()
    }

    pub fn log(&self) -> &Path {
        &self.0.log
    }

    /// Runs in the background, also again after a failure. Nothing to do once it's ready.
    pub fn start(&self) {
        {
            let mut state = self.0.state.locked();
            if matches!(state.0, Phase::Running { .. } | Phase::Ready) {
                return;
            }
            *state = (Phase::Running { step: 0 }, VecDeque::new());
        }
        (self.0.changed)();
        let setup = self.clone();
        thread::spawn(move || setup.run());
    }

    fn set(&self, phase: Phase) {
        self.0.state.locked().0 = phase;
        (self.0.changed)();
    }

    fn run(&self) {
        let mut log = Log::open(&self.0.log);
        let Stamp { app_version, wheel_sha256 } = &self.0.expected;
        let now = OffsetDateTime::now_utc().format(&Rfc3339).unwrap_or_default();
        log.write(&format!("=== PostLab runtime setup {now} app {app_version}, wheel sha256 {wheel_sha256}"));
        match self.install(&mut log) {
            Ok(()) => {
                log.write("=== setup finished");
                self.set(Phase::Ready);
            }
            Err((step, message)) => {
                log.write(&format!("!!! step {} failed: {message}", step + 1));
                self.set(Phase::Failed { step, message });
                self.try_again_later();
            }
        }
    }

    /// After 1 minute, 5, and then every 15: after an update nobody may be there to press Retry.
    fn try_again_later(&self) {
        let Inner { pace, failures, runner, .. } = &*self.0;
        if runner.is_closed() {
            return;
        }
        let failed = failures.fetch_add(1, Ordering::Relaxed) + 1;
        let wait = *pace * [1, 5, 15][(failed as usize - 1).min(2)];
        let weak = Arc::downgrade(&self.0);
        thread::spawn(move || {
            thread::sleep(wait);
            // Unless Retry was pressed, and it failed again since.
            if let Some(inner) = weak.upgrade().filter(|inner| inner.failures.load(Ordering::Relaxed) == failed) {
                Self(inner).start();
            }
        });
    }

    fn install(&self, log: &mut Log) -> Result<(), (usize, String)> {
        let Inner { layout, steps, .. } = &*self.0;
        self.start_clean().map_err(|e| (0, format!("could not prepare {}: {e}", layout.root.display())))?;
        for (index, step) in steps.iter().enumerate() {
            self.set(Phase::Running { step: index });
            log.write(&format!("--- step {} of {}: {}", index + 1, steps.len(), step.title));
            self.run_step(step, log).map_err(|why| (index, why))?;
        }
        let written = self.0.expected.write(&layout.stamp());
        written.map_err(|e| (steps.len() - 1, format!("could not write {}: {e}", layout.stamp().display())))
    }

    /// An environment left by another version must not survive.
    fn start_clean(&self) -> io::Result<()> {
        let layout = &self.0.layout;
        let gone = |result: io::Result<()>| match result {
            Err(e) if e.kind() != io::ErrorKind::NotFound => Err(e),
            _ => Ok(()),
        };
        gone(fs::remove_file(layout.stamp()))?;
        gone(fs::remove_dir_all(layout.venv()))?;
        fs::create_dir_all(&layout.root)
    }

    fn run_step(&self, step: &Step, log: &mut Log) -> Result<(), String> {
        if let Some(prepare) = &step.prepare {
            prepare().map_err(|e| e.to_string())?;
        }
        let name = step.command.program.file_name().unwrap_or_default().display();
        log.write(&format!("$ {name} {}", step.command.args.join(" ")));
        let ended = self.0.runner.start(step.command.clone()).and_then(|mut child| {
            for line in child.by_ref() {
                let line = line.trim_end_matches('\r');
                log.write(line);
                self.keep(line);
            }
            child.finish()
        });
        match ended {
            // Quitting stops the step, and a stopped child isn't an error: don't take it for done.
            Ok(()) if self.0.runner.is_closed() => Err("PostLab was quit".into()),
            Ok(()) => Ok(()),
            Err(ProcessFailure::Exited { code, .. }) => {
                Err(in_words(&self.recent_lines())
                    .map_or_else(|| format!("{name} exited with code {code}"), String::from))
            }
            Err(ProcessFailure::LaunchFailed(why)) => {
                Err(format!("could not start {}: {why}", step.command.program.display()))
            }
        }
    }

    fn keep(&self, line: &str) {
        {
            let recent = &mut self.0.state.locked().1;
            recent.push_back(line.into());
            if recent.len() > KEPT_LINES {
                recent.pop_front();
            }
        }
        (self.0.changed)();
    }
}

/// Why uv failed, when a person can do something about it. All of its output is on the page too.
fn in_words(output: &[String]) -> Option<&'static str> {
    let says = |texts: &[&str]| output.iter().any(|line| texts.iter().any(|text| line.contains(text)));
    if says(&["No space left on device"]) {
        return Some("this Mac's disk is full. Free at least 2 GB");
    }
    let offline = ["error sending request", "error decoding response body", "operation timed out", "dns error"];
    says(&offline).then_some("there's no internet connection, or it's too slow")
}

/// Failing to log never stops setup.
struct Log(Option<File>);

impl Log {
    fn open(path: &Path) -> Self {
        if let Some(dir) = path.parent() {
            let _ = fs::create_dir_all(dir);
        }
        Self(OpenOptions::new().create(true).append(true).open(path).ok())
    }

    fn write(&mut self, line: &str) {
        if let Some(file) = &mut self.0 {
            let _ = writeln!(file, "{line}");
        }
    }
}
