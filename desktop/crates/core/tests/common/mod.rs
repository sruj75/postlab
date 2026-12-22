//! Shared by the tests: fake children, temporary folders, waiting.
#![allow(dead_code)]

use std::path::{Path, PathBuf};
use std::sync::Arc;
use std::time::{Duration, Instant};

use postlab_core::helpers::{Changed, Helpers};
use postlab_core::hosts::HostInfo;
use postlab_core::pairing::PairingCode;
use postlab_core::process::{Command, ProcessRunner};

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

/// The fixtures Python, Swift and Rust share.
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
                "postlab.link" => "fake_link.sh",
                "postlab.recipes.chat" => "fake_chat.sh",
                "postlab.recipes.close" => "fake_close.sh",
                _ => "fake_recipe.sh",
            };
            let mut command = sh("");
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

pub fn unwatched() -> Changed {
    Arc::new(|| {})
}

pub fn code(letter: char) -> PairingCode {
    PairingCode { endpoint_id: letter.to_string().repeat(64), key: format!("key-{letter}-0123456789abcdef") }
}

pub fn host_info(name: &str) -> HostInfo {
    serde_json::from_str(&std::fs::read_to_string(fixture(name)).unwrap()).unwrap()
}
