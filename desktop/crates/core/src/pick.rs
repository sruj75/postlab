//! Which Mac gets the job, and why the others can't have it (SPEC-group: Sending the job).

use crate::hosts::{HostStatus, SavedHost};
use crate::words::MODELS;

/// What the job needs of a Mac.
pub struct Need<'a> {
    pub base_model: &'a str,
    /// Our own PostLab's.
    pub version: &'a str,
    /// This Mac, in case it's among them.
    pub own_endpoint: Option<&'a str>,
}

pub struct Candidate {
    pub host: SavedHost,
    pub status: HostStatus,
    /// Our own done job still holds it.
    pub holds_ours: bool,
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Cant {
    ThisMac,
    Connecting,
    Unreachable,
    NotLending,
    KeyRefused,
    OldPairing,
    HoldsYourJob,
    Busy,
    OnBattery,
    LowBattery,
    OtherVersion,
    TooSmall,
}

impl Cant {
    /// After "Apple M1 Pro, 16 GB: ".
    pub fn words(self) -> &'static str {
        match self {
            Self::ThisMac => "it's this Mac",
            Self::Connecting => "still connecting",
            Self::Unreachable => "can't be reached",
            Self::NotLending => "its owner has turned sharing off",
            Self::KeyRefused => "didn't accept the key",
            Self::OldPairing => "needs to be paired again",
            Self::HoldsYourJob => "still has your last job. Finish it in Jobs to free this Mac",
            Self::Busy => "busy with a job",
            Self::OnBattery => "on battery",
            Self::LowBattery => "battery low",
            Self::OtherVersion => "has another version of PostLab",
            Self::TooSmall => "not enough memory for this model",
        }
    }

    /// A Mac's own refusal of a job it was sent. None for any other failure: that one would happen
    /// on every Mac.
    pub fn refusal(code: &str) -> Option<Self> {
        Some(match code {
            "busy" => Self::Busy,
            "on_battery" => Self::OnBattery,
            "low_battery" => Self::LowBattery,
            "insufficient_memory" => Self::TooSmall,
            "unavailable" => Self::Unreachable,
            "unauthorized" => Self::KeyRefused,
            _ => return None,
        })
    }
}

impl Candidate {
    /// None if it can take the job, as far as we know.
    pub fn cant(&self, need: &Need) -> Option<Cant> {
        if need.own_endpoint.is_some() && self.host.endpoint_id.as_deref() == need.own_endpoint {
            return Some(Cant::ThisMac);
        }
        let info = match &self.status {
            HostStatus::Online(info) => info,
            HostStatus::Checking => return Some(Cant::Connecting),
            HostStatus::Offline(_) => return Some(Cant::Unreachable),
            HostStatus::NotLending => return Some(Cant::NotLending),
            HostStatus::BadKey => return Some(Cant::KeyRefused),
            HostStatus::PairAgain => return Some(Cant::OldPairing),
        };
        let model = MODELS.iter().find(|model| model.id == need.base_model);
        if info.busy {
            Some(if self.holds_ours { Cant::HoldsYourJob } else { Cant::Busy })
        } else if info.paused_for_battery() {
            Some(Cant::OnBattery)
        } else if info.battery_low {
            Some(Cant::LowBattery)
        } else if self.version().is_some_and(|version| version != need.version) {
            Some(Cant::OtherVersion)
        } else if model.is_some_and(|model| !model.fits(info)) {
            Some(Cant::TooSmall)
        } else {
            None
        }
    }

    fn version(&self) -> Option<&str> {
        let said = self.status.info().map(|info| info.version.as_str()).filter(|version| !version.is_empty());
        said.or(self.host.version.as_deref())
    }

    fn room(&self) -> f64 {
        self.status.info().map_or(0.0, |info| info.max_model_gb)
    }

    pub fn why_not(&self, cant: Cant) -> String {
        format!("{}: {}", self.host.display_name(), cant.words())
    }
}

/// The one with the most memory for jobs, of those that can. The first one listed, if it's even.
pub fn best<'a>(candidates: &'a [Candidate], need: &Need) -> Option<&'a Candidate> {
    let able = candidates.iter().filter(|c| c.cant(need).is_none());
    able.reduce(|best, next| if next.room() > best.room() { next } else { best })
}
