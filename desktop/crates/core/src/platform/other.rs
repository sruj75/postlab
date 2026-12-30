//! Stand-ins that let the core compile on Windows and Linux. Not finished, and not shipped.

use std::fs::{self, File};
use std::io;
use std::path::{Path, PathBuf};
use std::process::{Child, ExitStatus};
use std::time::Duration;

use super::Dirs;
use crate::power::{PowerSource, PowerState, SleepBlocker};
use crate::spare::Spare;

pub const VENV_PYTHON: &str = if cfg!(windows) { "Scripts/python.exe" } else { "bin/python" };

pub fn home() -> PathBuf {
    std::env::home_dir().unwrap_or_default()
}

pub fn dirs(home: &Path) -> Dirs {
    let base = home.join(".postlab");
    Dirs { support: base.clone(), caches: base.join("cache"), logs: base.join("logs") }
}

pub fn terminate(child: &mut Child) {
    let _ = child.kill();
}

pub fn exit_code(status: ExitStatus) -> i32 {
    status.code().unwrap_or(-1)
}

pub fn create_private_dir(_dir: &Path) -> io::Result<()> {
    Err(io::Error::other("PostLab can't keep key files private on this system yet"))
}

pub fn create_private_file(_path: &Path) -> io::Result<File> {
    Err(io::Error::other("PostLab can't keep key files private on this system yet"))
}

pub fn is_executable(path: &Path) -> bool {
    fs::metadata(path).is_ok_and(|m| m.is_file())
}

pub fn show_in_folder(_path: &Path) {}

pub fn open_page(_address: &str) {}

pub fn can_replace(_bundle: &Path) -> bool {
    false
}

pub fn reopen(_bundle: &Path, _args: &[&str]) -> io::Result<()> {
    Err(io::Error::other("PostLab can't restart itself on this system yet"))
}

pub fn account_name() -> Option<String> {
    None
}

pub fn chip() -> String {
    "This computer".into()
}

pub fn os_number() -> String {
    "?".into()
}

pub fn os_version() -> String {
    std::env::consts::OS.into()
}

pub fn crash_reports(home: &Path) -> PathBuf {
    home.join("crash-reports")
}

pub fn memory_gb() -> f64 {
    0.0
}

pub struct SystemSpare;

impl Spare for SystemSpare {
    fn quiet_for(&self) -> Duration {
        Duration::ZERO
    }
    fn is_watched(&self) -> bool {
        true
    }
    fn free_gb(&self) -> f64 {
        0.0
    }
}

pub struct SystemPower;

impl PowerSource for SystemPower {
    fn state(&self) -> PowerState {
        PowerState::Ac
    }
    fn has_battery(&self) -> bool {
        false
    }
    fn battery_percent(&self) -> Option<u32> {
        None
    }
    fn watch(&self, _changed: Box<dyn Fn() + Send + Sync>) {}
    fn watch_sleep(&self, _told: Box<dyn Fn(bool) + Send + Sync>) {}
}

pub struct SystemSleep;

impl SystemSleep {
    pub fn new(_name: &str) -> Self {
        Self
    }
}

impl SleepBlocker for SystemSleep {
    fn begin(&self) {}
    fn end(&self) {}
}
