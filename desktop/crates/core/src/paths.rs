//! Where PostLab keeps things on disk (SPEC-app-shell). The same folders as 0.2.

use std::path::{Path, PathBuf};

use time::OffsetDateTime;
use time::macros::format_description;

use crate::platform;

#[derive(Clone, Debug, PartialEq, Eq)]
pub struct AppPaths {
    pub home: PathBuf,
    pub support: PathBuf,
    pub logs: PathBuf,
    /// uv's download cache, so a retried setup doesn't download everything again.
    pub uv_cache: PathBuf,
}

impl AppPaths {
    pub fn new(home: &Path) -> Self {
        let dirs = platform::dirs(home);
        Self {
            home: home.into(),
            support: dirs.support.join("PostLab"),
            logs: dirs.logs.join("PostLab"),
            uv_cache: dirs.caches.join("PostLab/uv"),
        }
    }

    /// Key files and other short-lived things.
    pub fn run(&self) -> PathBuf {
        self.support.join("run")
    }

    /// The renter's job folders; the same place `sl_basic` uses by default.
    pub fn rent_jobs(&self) -> PathBuf {
        self.support.join("rent/jobs")
    }

    /// The recipes' own folders, one for each run.
    pub fn rent_runs(&self) -> PathBuf {
        self.support.join("rent/runs")
    }

    pub fn runtime(&self) -> PathBuf {
        self.support.join("runtime")
    }

    pub fn settings(&self) -> PathBuf {
        self.support.join("settings.json")
    }

    pub fn connections(&self) -> PathBuf {
        self.support.join("connections.json")
    }

    pub fn setup_log(&self) -> PathBuf {
        self.logs.join("setup.log")
    }

    /// One log per Python module and day.
    pub fn log(&self, module: &str) -> PathBuf {
        let now = OffsetDateTime::now_local().unwrap_or_else(|_| OffsetDateTime::now_utc());
        let day = now.format(format_description!("[year]-[month]-[day]")).unwrap_or_default();
        self.logs.join(format!("{module}-{day}.log"))
    }
}
