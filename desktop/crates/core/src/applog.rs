//! PostLab's own log: which version ran on what, what went wrong, and crashes. It stays on this Mac.
//!
//! The Python helpers have logs of their own (`paths.rs`); this one is for the app around them.

use std::backtrace::Backtrace;
use std::fs::{self, OpenOptions};
use std::io::Write;
use std::path::{Path, PathBuf};
use std::sync::OnceLock;
use std::time::SystemTime;

use serde::{Deserialize, Serialize};
use time::format_description::well_known::Rfc3339;
use time::{Date, Duration, OffsetDateTime};

use crate::files::write_atomic;
use crate::paths::{AppPaths, DAY};
use crate::platform;

/// Days that a log is kept.
const KEPT: i64 = 14;

static LOG: OnceLock<AppLog> = OnceLock::new();

/// Adds a line to PostLab's log. Before `start`, or when it can't be written, only to stderr.
pub fn note(line: &str) {
    eprintln!("{line}");
    if let Some(log) = LOG.get() {
        log.write(line);
    }
}

/// Starts the log of this process, and has crashes written to it.
pub fn start(paths: &AppPaths, version: &str, how: &str) {
    let log = LOG.get_or_init(|| AppLog::new(paths));
    delete_old(&paths.logs, OffsetDateTime::now_utc().date());
    log.opened(version, how);
    let before = std::panic::take_hook();
    std::panic::set_hook(Box::new(move |crash| {
        let thread = std::thread::current();
        log.write(&format!(
            "!!! crash in thread {}: {crash}\n{}",
            thread.name().unwrap_or("without a name"),
            Backtrace::force_capture()
        ));
        before(crash);
    }));
}

/// PostLab is closing as it should.
pub fn end() {
    if let Some(log) = LOG.get() {
        log.closed();
    }
}

/// The PostLab that's open. If the file is still there at the next start, that one didn't close.
#[derive(Serialize, Deserialize)]
struct Open {
    version: String,
    since: String,
}

pub struct AppLog {
    paths: AppPaths,
}

impl AppLog {
    pub fn new(paths: &AppPaths) -> Self {
        Self { paths: paths.clone() }
    }

    pub fn path(&self) -> PathBuf {
        self.paths.log("postlab.app")
    }

    fn marker(&self) -> PathBuf {
        self.paths.support.join("open.json")
    }

    pub fn opened(&self, version: &str, how: &str) {
        let marker = self.marker();
        if let Ok(left) = fs::read(&marker) {
            let since = fs::metadata(&marker).and_then(|file| file.modified()).ok();
            let last = serde_json::from_slice::<Open>(&left);
            let last = last.map_or("the last one".into(), |last| format!("{}, opened {}", last.version, last.since));
            self.write(&format!("!!! PostLab didn't close properly: {last}"));
            for report in since.map(|since| self.reports(since)).unwrap_or_default() {
                self.write(&format!("!!! crash report by the system: {}", report.display()));
            }
        }
        self.write(&format!(
            "=== PostLab {version} opened {how}, {}, {}, {:.0} GB",
            platform::os_version(),
            platform::chip(),
            platform::memory_gb()
        ));
        let open = Open { version: version.into(), since: now() };
        let _ = fs::create_dir_all(&self.paths.support);
        let _ = serde_json::to_vec(&open).map(|open| write_atomic(&marker, &open));
    }

    pub fn closed(&self) {
        self.write("=== PostLab closed");
        let _ = fs::remove_file(self.marker());
    }

    /// Failing to log never stops PostLab.
    pub fn write(&self, line: &str) {
        let path = self.path();
        let _ = path.parent().map(fs::create_dir_all);
        if let Ok(mut file) = OpenOptions::new().create(true).append(true).open(path) {
            let _ = file.write_all(format!("{} {line}\n", now()).as_bytes());
        }
    }

    /// What the system wrote about PostLab crashing since then.
    fn reports(&self, since: SystemTime) -> Vec<PathBuf> {
        let is_ours = |path: &Path| {
            let name = path.file_name().unwrap_or_default().to_string_lossy();
            name.starts_with("PostLab") && path.extension().is_some_and(|end| end == "ips")
        };
        let is_new = |path: &Path| fs::metadata(path).and_then(|file| file.modified()).is_ok_and(|at| at >= since);
        let files = fs::read_dir(platform::crash_reports(&self.paths.home)).into_iter().flatten().flatten();
        files.map(|file| file.path()).filter(|path| is_ours(path) && is_new(path)).collect()
    }
}

fn now() -> String {
    OffsetDateTime::now_utc().format(&Rfc3339).unwrap_or_default()
}

/// One of PostLab's own logs: `<module>-<year>-<month>-<day>.log`.
pub struct Dated {
    pub path: PathBuf,
    pub module: String,
    /// In this form, later days are greater.
    pub day: String,
}

pub fn dated(logs: &Path) -> Vec<Dated> {
    let files = fs::read_dir(logs).into_iter().flatten().flatten().map(|file| file.path());
    files
        .filter_map(|path| {
            let name = path.file_name()?.to_str()?.strip_suffix(".log")?;
            let (module, day) = name.split_at_checked(name.len().checked_sub(11)?)?;
            let day = day.strip_prefix('-')?;
            let is_day =
                day.bytes().enumerate().all(|(i, b)| if i == 4 || i == 7 { b == b'-' } else { b.is_ascii_digit() });
            (is_day && module.starts_with("postlab.")).then(|| Dated {
                module: module.into(),
                day: day.into(),
                path: path.clone(),
            })
        })
        .collect()
}

/// Only PostLab's own logs of a day. The setup's has none, and stays.
pub fn delete_old(logs: &Path, today: Date) {
    let first = today.saturating_sub(Duration::days(KEPT)).format(DAY).unwrap_or_default();
    for log in dated(logs).into_iter().filter(|log| log.day < first) {
        let _ = fs::remove_file(log.path);
    }
}
