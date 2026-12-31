//! Shared by the tests: fake children, temporary folders, waiting.
#![allow(dead_code)]

use std::path::{Path, PathBuf};
use std::sync::{Arc, Mutex};
use std::time::{Duration, Instant};

use postlab_core::connections::{Connections, Taken};
use postlab_core::helpers::{Changed, Helpers};
use postlab_core::hosts::HostInfo;
use postlab_core::power::{PowerSource, PowerState, SleepBlocker};
use postlab_core::process::{Command, ProcessRunner};
use postlab_core::sharing::{EngineClient, Offer, People, StopReason};
use postlab_core::spare::Spare;

pub fn fixture(name: &str) -> PathBuf {
    Path::new(env!("CARGO_MANIFEST_DIR")).join("tests/fixtures").join(name)
}

/// A folder of its own for one test, removed when the test ends.
pub struct TempDir(pub PathBuf);

impl TempDir {
    pub fn new() -> Self {
        let dir = std::env::temp_dir().join(format!("postlab-test-{}", postlab_core::keyfile::uuid()));
        std::fs::create_dir_all(&dir).unwrap();
        Self(dir)
    }

    pub fn join(&self, name: &str) -> PathBuf {
        self.0.join(name)
    }
}

impl Drop for TempDir {
    fn drop(&mut self) {
        let _ = std::fs::remove_dir_all(&self.0);
    }
}

/// /bin/sh running `script`, with a small fixed environment.
pub fn sh(script: &str) -> Command {
    Command {
        program: "/bin/sh".into(),
        args: vec!["-c".into(), script.into()],
        env: [("PATH".into(), "/usr/bin:/bin".into())].into(),
        ..Command::default()
    }
}

/// emit.sh: prints three lines, then "something went wrong" on stderr, then exits with `code`.
pub fn emit(code: i32, env: &[(&str, &str)]) -> Command {
    let mut command = sh("");
    command.args = vec![fixture("emit.sh").display().to_string(), code.to_string()];
    command.env.extend(env.iter().map(|(k, v)| (k.to_string(), v.to_string())));
    command
}

pub fn wait_until(what: &str, condition: impl FnMut() -> bool) {
    wait_up_to(Duration::from_secs(5), what, condition);
}

pub fn wait_up_to(timeout: Duration, what: &str, mut condition: impl FnMut() -> bool) {
    let deadline = Instant::now() + timeout;
    while !condition() {
        assert!(Instant::now() < deadline, "timed out waiting until {what}");
        std::thread::sleep(Duration::from_millis(10));
    }
}

pub fn is_alive(pid: u32) -> bool {
    unsafe { libc::kill(pid as i32, 0) == 0 }
}

/// The fixtures Python and Rust share.
pub fn shared_fixture(name: &str) -> String {
    let path = Path::new(env!("CARGO_MANIFEST_DIR")).join("../../../spec/fixtures").join(name);
    std::fs::read_to_string(path).unwrap()
}

/// Runs the fake scripts instead of Python. What they record lands in `<dir>/args*`.
pub fn fake_helpers(dir: &TempDir, env: &[(&str, &str)]) -> Helpers {
    let args_file = dir.join("args").display().to_string();
    let env: Vec<(String, String)> = env.iter().map(|(k, v)| (k.to_string(), v.to_string())).collect();
    Helpers {
        runner: ProcessRunner::new(Duration::from_millis(500)),
        command: Arc::new(move |module, args| {
            let script = match module {
                "postlab.engine" => "fake_engine.sh",
                "postlab.link" => "fake_link.pl",
                "postlab.gateway" => "fake_gateway.sh",
                "postlab.app.tryit" => "fake_chat.sh",
                "postlab.app.finish" => "fake_close.sh",
                _ => panic!("nothing pretends to be {module}"),
            };
            let mut command = sh("");
            if script.ends_with(".pl") {
                command.program = "/usr/bin/perl".into();
            }
            command.args = [vec![fixture(script).display().to_string()], args].concat();
            command.env.insert("FAKE_ARGS_FILE".into(), args_file.clone());
            command.env.extend(env.clone());
            command
        }),
        run_dir: dir.join("run"),
    }
}

/// What a fake script wrote to `<dir>/args<suffix>`; empty if it hasn't.
pub fn recorded(dir: &TempDir, suffix: &str) -> String {
    std::fs::read_to_string(dir.join(&format!("args{suffix}"))).unwrap_or_default()
}

/// A fake script (`gateway` or `link`) prints this.
pub fn say(dir: &TempDir, who: &str, line: &str) {
    let (writing, say) = (dir.join(&format!("args.{who}-writing")), dir.join(&format!("args.{who}-say")));
    wait_until("it took the last one", || !say.exists());
    std::fs::write(&writing, format!("{line}\n")).unwrap();
    std::fs::rename(writing, say).unwrap();
}

pub fn unwatched() -> Changed {
    Arc::new(|| {})
}

/// `b` presses a link of `a`'s. The messages are brought by hand.
pub fn connect(a: &Connections, b: &Connections) {
    let bring = |from: &Connections, to: &Connections| {
        for letter in from.letters() {
            assert_eq!(to.receive(letter.sealed()), Taken::Saved);
            from.letter_done(&letter, Taken::Saved);
        }
    };
    b.connect(&a.invite().unwrap()).unwrap();
    bring(b, a);
    bring(a, b);
}

/// A Mac's ID.
pub fn id(letter: char) -> String {
    letter.to_string().repeat(64)
}

pub fn host_info(name: &str) -> HostInfo {
    serde_json::from_str(&std::fs::read_to_string(fixture(name)).unwrap()).unwrap()
}

pub type Watcher = Arc<dyn Fn() + Send + Sync>;

pub type Sleeper = Arc<dyn Fn(bool) + Send + Sync>;

pub struct FakePower {
    now: Mutex<(PowerState, Option<u32>)>,
    has_battery: bool,
    watchers: Mutex<Vec<Watcher>>,
    sleepers: Mutex<Vec<Sleeper>>,
}

impl FakePower {
    pub fn new(state: PowerState, percent: Option<u32>) -> Arc<Self> {
        Arc::new(Self {
            now: Mutex::new((state, percent)),
            has_battery: percent.is_some(),
            watchers: Mutex::default(),
            sleepers: Mutex::default(),
        })
    }

    pub fn set(&self, state: PowerState, percent: u32) {
        *self.now.lock().unwrap() = (state, Some(percent));
        let watchers = self.watchers.lock().unwrap().clone();
        watchers.iter().for_each(|changed| changed());
    }

    /// The Mac goes to sleep, or is awake again.
    pub fn sleeps(&self, asleep: bool) {
        let sleepers = self.sleepers.lock().unwrap().clone();
        sleepers.iter().for_each(|told| told(asleep));
    }
}

impl PowerSource for FakePower {
    fn state(&self) -> PowerState {
        self.now.lock().unwrap().0
    }
    fn has_battery(&self) -> bool {
        self.has_battery
    }
    fn battery_percent(&self) -> Option<u32> {
        self.now.lock().unwrap().1
    }
    fn watch(&self, changed: Box<dyn Fn() + Send + Sync>) {
        self.watchers.lock().unwrap().push(changed.into());
    }
    fn watch_sleep(&self, told: Box<dyn Fn(bool) + Send + Sync>) {
        self.sleepers.lock().unwrap().push(told.into());
    }
}

/// Whether somebody is at the Mac, and what's free there.
pub struct FakeSpare {
    now: Mutex<(Duration, bool, f64)>,
}

impl Default for FakeSpare {
    fn default() -> Self {
        Self { now: Mutex::new((Duration::from_secs(3600), false, 1000.0)) }
    }
}

impl FakeSpare {
    pub fn quiet_for(&self, time: Duration) {
        self.now.lock().unwrap().0 = time;
    }
    pub fn watched(&self, watched: bool) {
        self.now.lock().unwrap().1 = watched;
    }
    pub fn free(&self, gb: f64) {
        self.now.lock().unwrap().2 = gb;
    }
}

impl Spare for FakeSpare {
    fn quiet_for(&self) -> Duration {
        self.now.lock().unwrap().0
    }
    fn is_watched(&self) -> bool {
        self.now.lock().unwrap().1
    }
    fn free_gb(&self) -> f64 {
        self.now.lock().unwrap().2
    }
}

/// (held now, times it was taken)
#[derive(Default)]
pub struct FakeSleep(pub Mutex<(bool, u32)>);

impl FakeSleep {
    pub fn held(&self) -> bool {
        self.0.lock().unwrap().0
    }
}

impl SleepBlocker for FakeSleep {
    fn begin(&self) {
        let mut state = self.0.lock().unwrap();
        if !state.0 {
            *state = (true, state.1 + 1);
        }
    }
    fn end(&self) {
        self.0.lock().unwrap().0 = false;
    }
}

#[derive(Default)]
pub struct FakeEngine {
    pub deleted: Mutex<Vec<(String, String, u16, StopReason)>>,
    pub failure: Mutex<Option<String>>,
    pub offers: Mutex<Vec<Offer>>,
    /// Who it was told may use this Mac, each time.
    pub people: Mutex<Vec<People>>,
}

impl FakeEngine {
    pub fn reasons(&self) -> Vec<StopReason> {
        self.deleted.lock().unwrap().iter().map(|d| d.3).collect()
    }
}

impl EngineClient for FakeEngine {
    fn delete_session(&self, session: &str, key: &str, port: u16, reason: StopReason) -> Result<(), String> {
        self.deleted.lock().unwrap().push((session.into(), key.into(), port, reason));
        self.failure.lock().unwrap().clone().map_or(Ok(()), Err)
    }

    fn set_offer(&self, offer: Offer, _key: &str, _port: u16) -> Result<(), String> {
        self.offers.lock().unwrap().push(offer);
        self.failure.lock().unwrap().clone().map_or(Ok(()), Err)
    }

    fn set_people(&self, people: &People, _key: &str, _port: u16) -> Result<(), String> {
        self.people.lock().unwrap().push(people.clone());
        self.failure.lock().unwrap().clone().map_or(Ok(()), Err)
    }
}
