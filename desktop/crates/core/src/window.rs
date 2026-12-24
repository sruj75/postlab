//! What the one window shows first, and what quitting asks (SPEC-app-window).

use serde::Serialize;

#[derive(Clone, Copy, Debug, PartialEq, Eq, Serialize)]
#[cfg_attr(test, derive(ts_rs::TS), ts(export, export_to = "core.ts"))]
#[serde(rename_all = "camelCase")]
pub enum Screen {
    Welcome,
    Setup,
    Home,
}

impl Screen {
    pub fn new(started: bool, runtime_ready: bool) -> Self {
        match (started, runtime_ready) {
            (false, _) => Self::Welcome,
            (true, false) => Self::Setup, // also after an update
            (true, true) => Self::Home,
        }
    }
}

/// Quit asks first when a job would be lost. None: just quit.
pub fn quit_warning(friends_job: bool, own_job: bool) -> Option<&'static str> {
    match (friends_job, own_job) {
        (false, false) => None,
        (true, false) => Some("Your friend's job on this Mac will stop, and they'll see an error."),
        (false, true) => Some(
            "Your fine-tune will stop, and its host may stay busy for up to 30 minutes. \
             To free it right away, cancel the job in Jobs first.",
        ),
        (true, true) => Some("Your friend's job on this Mac and your own fine-tune will both stop."),
    }
}
