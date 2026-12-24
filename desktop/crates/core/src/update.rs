//! When a new version may replace this one (SPEC-auto-update). Looking for it, downloading it and
//! putting it in place are Tauri's, in `src-tauri/src/updates.rs`.

/// Where the newest version is, as the window shows it.
#[derive(Clone, Debug, Default, PartialEq, Eq)]
pub enum Update {
    /// None that we know of, or still on its way here.
    #[default]
    None,
    /// Being put in place: PostLab restarts in a moment.
    Installing,
    /// Here, and waiting for its moment.
    Ready { version: String, problem: Option<String> },
}

/// What this Mac is doing with PostLab.
#[derive(Clone, Copy, Debug, Default)]
pub struct Now {
    pub friends_job: bool,
    pub own_job: bool,
    pub self_test: bool,
    pub setup: bool,
    pub window: bool,
}

/// Why an update waits, the most important first.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum InTheWay {
    FriendsJob,
    OwnJob,
    SelfTest,
    Setup,
    /// It may hold a form that's half filled in.
    Window,
}

impl Now {
    pub fn in_the_way(self) -> Option<InTheWay> {
        [
            (self.friends_job, InTheWay::FriendsJob),
            (self.own_job, InTheWay::OwnJob),
            (self.self_test, InTheWay::SelfTest),
            (self.setup, InTheWay::Setup),
            (self.window, InTheWay::Window),
        ]
        .into_iter()
        .find_map(|(there, what)| there.then_some(what))
    }
}

impl InTheWay {
    /// **Update now** is a yes to this, but never to stopping a job.
    pub fn can_be_overruled(self) -> bool {
        self == Self::Window
    }

    pub fn words(self) -> &'static str {
        match self {
            Self::FriendsJob => "It installs when your friend's job on this Mac is over.",
            Self::OwnJob => "It installs when your fine-tune is over.",
            Self::SelfTest => "It installs when the Self-test is over.",
            Self::Setup => "It installs when setup is over.",
            Self::Window => "It installs by itself once you close this window.",
        }
    }
}
