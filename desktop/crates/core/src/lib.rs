//! PostLab without a window: processes, hosts, jobs, sharing (SPEC-desktop).
//!
//! Nothing here knows about Tauri. OS-specific code lives in `platform` only.

pub mod keyfile;
pub mod launcher;
pub mod paths;
pub mod platform;
pub mod process;
pub mod secrets;
pub mod sync;
