//! Everything that differs between operating systems. Only macOS is real for now; the other file
//! lets the core compile elsewhere, so nothing Mac-only creeps into the rest.

use std::path::PathBuf;

#[cfg(target_os = "macos")]
mod macos;
#[cfg(target_os = "macos")]
mod macos_power;
#[cfg(target_os = "macos")]
mod macos_spare;
#[cfg(target_os = "macos")]
pub use {macos::*, macos_power::*, macos_spare::*};
#[cfg(not(target_os = "macos"))]
mod other;
#[cfg(not(target_os = "macos"))]
pub use other::*;

/// The user's folders for apps.
pub struct Dirs {
    pub support: PathBuf,
    pub caches: PathBuf,
    pub logs: PathBuf,
}
