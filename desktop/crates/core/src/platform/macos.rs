use std::fs::{self, DirBuilder, File, OpenOptions, Permissions};
use std::io;
use std::os::unix::fs::{DirBuilderExt, OpenOptionsExt, PermissionsExt};
use std::os::unix::process::ExitStatusExt;
use std::path::{Path, PathBuf};
use std::process::{Child, ExitStatus};

use super::Dirs;

/// Where a venv keeps its interpreter.
pub const VENV_PYTHON: &str = "bin/python";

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

/// Selects a file in the Finder.
pub fn show_in_folder(path: &Path) {
    if let Ok(mut open) = std::process::Command::new("/usr/bin/open").arg("-R").arg(path).spawn() {
        std::thread::spawn(move || open.wait());
    }
}

/// Opens a web page in the user's browser.
pub fn open_page(address: &str) {
    if let Ok(mut open) = std::process::Command::new("/usr/bin/open").arg(address).spawn() {
        std::thread::spawn(move || open.wait());
    }
}

/// The full name of the user's account, if it has one.
pub fn account_name() -> Option<String> {
    let mut found = std::ptr::null_mut();
    let mut buffer = [0; 4096];
    // SAFETY: a passwd is numbers and pointers, so zeros are one.
    let mut entry: libc::passwd = unsafe { std::mem::zeroed() };
    // SAFETY: every pointer is to something that outlives the call, and the length is the buffer's.
    unsafe { libc::getpwuid_r(libc::getuid(), &mut entry, buffer.as_mut_ptr(), buffer.len(), &mut found) };
    if found.is_null() || entry.pw_gecos.is_null() {
        return None;
    }
    // SAFETY: it was found, so this is a text that ends with a zero, inside the buffer.
    let name = unsafe { std::ffi::CStr::from_ptr(entry.pw_gecos) }.to_str().ok()?;
    name.split(',').next().filter(|name| !name.trim().is_empty()).map(Into::into) // then rooms and phones
}

/// e.g. "Apple M2".
pub fn chip() -> String {
    system_text(c"machdep.cpu.brand_string").unwrap_or_else(|| "Mac".into())
}

/// e.g. "15.6".
pub fn os_number() -> String {
    system_text(c"kern.osproductversion").unwrap_or_else(|| "?".into())
}

/// e.g. "macOS 15.6 (24G84)".
pub fn os_version() -> String {
    format!("macOS {} ({})", os_number(), system_text(c"kern.osversion").unwrap_or_else(|| "?".into()))
}

fn system_text(name: &std::ffi::CStr) -> Option<String> {
    let mut buffer = [0u8; 128];
    let mut size = buffer.len();
    // SAFETY: the buffer outlives the call, and `size` is its length.
    let result =
        unsafe { libc::sysctlbyname(name.as_ptr(), buffer.as_mut_ptr().cast(), &mut size, std::ptr::null_mut(), 0) };
    let text = std::ffi::CStr::from_bytes_until_nul(&buffer).ok().filter(|_| result == 0)?;
    text.to_str().ok().filter(|text| !text.is_empty()).map(Into::into)
}

/// Where macOS keeps its reports of apps that crashed.
pub fn crash_reports(home: &Path) -> PathBuf {
    home.join("Library/Logs/DiagnosticReports")
}

pub fn memory_gb() -> f64 {
    let mut bytes = 0u64;
    let mut size = size_of::<u64>();
    // SAFETY: hw.memsize is a 64-bit number, and `size` says that's the room there is.
    unsafe {
        let value = (&raw mut bytes).cast();
        libc::sysctlbyname(c"hw.memsize".as_ptr(), value, &mut size, std::ptr::null_mut(), 0);
    }
    bytes as f64 / 1_073_741_824.0
}

/// Whether the app at `bundle` can be replaced without an administrator's password.
pub fn can_replace(bundle: &Path) -> bool {
    let writable = |path: &Path| {
        let path = std::ffi::CString::new(path.as_os_str().as_encoded_bytes());
        // SAFETY: a plain check of a path that outlives the call.
        path.is_ok_and(|path| unsafe { libc::access(path.as_ptr(), libc::W_OK) } == 0)
    };
    writable(bundle) && bundle.parent().is_some_and(writable)
}

/// Opens the app again once this process is gone. Not as its child: macOS may kill those with it.
pub fn reopen(bundle: &Path, args: &[&str]) -> io::Result<()> {
    use std::os::unix::process::CommandExt;
    let script = r#"while kill -0 "$1" 2>/dev/null; do sleep 0.1; done; app=$2; shift 2; home=$CFFIXED_USER_HOME; exec /usr/bin/open ${home:+--env "CFFIXED_USER_HOME=$home"} "$app" --args "$@""#;
    // (A check build keeps its own home.)
    let mut shell = std::process::Command::new("/bin/sh");
    shell.args(["-c", script, "sh"]).arg(std::process::id().to_string()).arg(bundle).args(args);
    shell.process_group(0).spawn().map(drop)
}
