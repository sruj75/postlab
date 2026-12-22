//! Stand-ins that let the core compile on Windows and Linux. Not finished, and not shipped.

use std::fs::{self, File};
use std::io;
use std::path::{Path, PathBuf};
use std::process::{Child, ExitStatus};

use super::Dirs;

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
