use std::fs::{self, DirBuilder, File, OpenOptions, Permissions};
use std::io;
use std::os::unix::fs::{DirBuilderExt, OpenOptionsExt, PermissionsExt};
use std::os::unix::process::ExitStatusExt;
use std::path::{Path, PathBuf};
use std::process::{Child, ExitStatus};

use super::Dirs;

/// The user's home folder. `CFFIXED_USER_HOME` moves it, as it does for Apple's own frameworks:
/// check builds use that to stay apart from the installed PostLab.
pub fn home() -> PathBuf {
    std::env::var_os("CFFIXED_USER_HOME")
        .filter(|h| !h.is_empty())
        .map(PathBuf::from)
        .or_else(std::env::home_dir)
        .unwrap_or_else(|| "/".into())
}

pub fn dirs(home: &Path) -> Dirs {
    let library = home.join("Library");
    Dirs { support: library.join("Application Support"), caches: library.join("Caches"), logs: library.join("Logs") }
}

/// Asks a child that hasn't been reaped yet to exit.
pub fn terminate(child: &mut Child) {
    // SAFETY: plain syscall; the caller holds the child unreaped, so the pid is still its own.
    unsafe { libc::kill(child.id() as libc::pid_t, libc::SIGTERM) };
}

/// The exit code, or minus the signal's number.
pub fn exit_code(status: ExitStatus) -> i32 {
    status.code().unwrap_or_else(|| -status.signal().unwrap_or(1))
}

pub fn create_private_dir(dir: &Path) -> io::Result<()> {
    DirBuilder::new().recursive(true).mode(0o700).create(dir)?;
    fs::set_permissions(dir, Permissions::from_mode(0o700))
}

pub fn create_private_file(path: &Path) -> io::Result<File> {
    OpenOptions::new().write(true).create_new(true).mode(0o600).custom_flags(libc::O_NOFOLLOW).open(path)
}

pub fn is_executable(path: &Path) -> bool {
    fs::metadata(path).is_ok_and(|m| m.is_file() && m.permissions().mode() & 0o111 != 0)
}
