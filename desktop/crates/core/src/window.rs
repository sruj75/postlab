//! What the one window shows first, and what quitting asks (SPEC-app-window).

use serde::Serialize;

#[derive(Clone, Copy, Debug, PartialEq, Eq, Serialize)]
#[cfg_attr(test, derive(ts_rs::TS), ts(export, export_to = "core.ts"))]
#[serde(rename_all = "camelCase")]
pub enum Screen {
    /// The very first install.
    Welcome,
    /// The same after an update.
    Setup,
    Home,
}

impl Screen {
    /// `started`: it was home before.
    pub fn new(started: bool, runtime_ready: bool) -> Self {
        match (started, runtime_ready) {
            (_, true) => Self::Home,
            (true, false) => Self::Setup,
            (false, false) => Self::Welcome,
        }
    }
}

/// Quit asks first when a job would be lost. None: just quit. `from_code`: the own job is a script's.
pub fn quit_warning(friends_job: bool, own_job: bool, from_code: bool) -> Option<&'static str> {
    match (friends_job, own_job) {
        (false, false) => None,
        (true, false) => Some("Your friend's job on this Mac will stop, and they'll see an error."),
        (false, true) if from_code => {
            Some("Your script's run will stop. The script can start again from the last state it saved.")
        }
        (false, true) => Some("Your fine-tune will stop, and it can't be carried on."),
        (true, true) => Some("Your friend's job on this Mac and your own fine-tune will both stop."),
    }
}
