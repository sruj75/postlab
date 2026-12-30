//! Which Mac gets the job, and why the others can't have it (SPEC-connections).

use crate::hosts::{HostInfo, HostStatus, SavedHost};
use crate::speeds::Speeds;
use crate::words::MODELS;

/// What the job needs of a Mac.
pub struct Need<'a> {
    pub base_model: &'a str,
    /// Our own PostLab's.
    pub version: &'a str,
    /// This Mac, in case it's among them.
    pub own_endpoint: Option<&'a str>,
    /// Macs that have another run of ours.
    pub taken: &'a [String],
    /// Macs that said no to this run for good.
    pub not_on: &'a [String],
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
    Offline,
    NotLetIn,
    HoldsYourJob,
    HasYourRun,
    SaidNo,
    Busy,
    OnBattery,
    LowBattery,
    NotNow,
    TooFull,
    OtherVersion,
    TooSmall,
}

impl Cant {
    /// After "Apple M1 Pro, 16 GB: ".
    pub fn words(self) -> &'static str {
        match self {
            Self::ThisMac => "it's this Mac",
            Self::Offline => "offline",
            Self::NotLetIn => "didn't let this Mac in",
            Self::HoldsYourJob => "still has your last job. Finish it in Jobs to free this Mac",
            Self::HasYourRun => "has another run of yours",
            Self::SaidNo => "didn't keep this run",
            Self::Busy => "busy with a job",
            Self::OnBattery => "on battery",
            Self::LowBattery => "battery low",
            Self::NotNow => "not available right now",
            Self::TooFull => "too little free memory right now",
            Self::OtherVersion => "has another version of PostLab",
            Self::TooSmall => "not enough memory for this model",
        }
    }

    /// It may be able to in a while, without anybody doing more than using their Mac.
    pub fn passes(self) -> bool {
        matches!(
            self,
            Self::HoldsYourJob
                | Self::HasYourRun
                | Self::Busy
                | Self::OnBattery
                | Self::LowBattery
                | Self::NotNow
                | Self::TooFull
        )
    }

    /// A Mac's own refusal of a job it was sent. None for any other failure: that one would happen
    /// on every Mac.
    pub fn refusal(code: &str) -> Option<Self> {
        Some(match code {
            "busy" => Self::Busy,
            "on_battery" => Self::OnBattery,
            "low_battery" => Self::LowBattery,
            "not_available" => Self::NotNow,
            "insufficient_memory" => Self::TooSmall,
            "unavailable" => Self::Offline,
            "unauthorized" => Self::NotLetIn,
            _ => return None,
        })
    }
}

impl Candidate {
    /// None if it can take the job, as far as we know.
    pub fn cant(&self, need: &Need) -> Option<Cant> {
        self.cant_take(need, true)
    }

    /// The same for some layers of the model, however big all of it is.
    pub fn cant_take_part(&self, need: &Need) -> Option<Cant> {
        self.cant_take(need, false)
    }

    fn cant_take(&self, need: &Need, whole: bool) -> Option<Cant> {
        if need.own_endpoint.is_some() && Some(self.host.endpoint_id.as_str()) == need.own_endpoint {
            return Some(Cant::ThisMac);
        }
        let HostStatus::Online(info) = &self.status else { return Some(Cant::Offline) };
        let among = |macs: &[String]| macs.iter().any(|id| *id == self.host.endpoint_id);
        let model = MODELS.iter().find(|model| model.id == need.base_model);
        if among(need.not_on) {
            Some(Cant::SaidNo)
        } else if whole && model.is_some_and(|model| !model.fits(info)) {
            Some(Cant::TooSmall) // first: it never will, however long a run waits
        } else if among(need.taken) {
            Some(Cant::HasYourRun)
        } else if info.busy {
            Some(if self.holds_ours { Cant::HoldsYourJob } else { Cant::Busy })
        } else if info.paused_for_battery() {
            Some(Cant::OnBattery)
        } else if info.battery_low {
            Some(Cant::LowBattery)
        } else if !info.available {
            Some(Cant::NotNow)
        } else if whole && model.is_some_and(|model| model.need_gb > info.room()) {
            Some(Cant::TooFull)
        } else if info.version != need.version {
            Some(Cant::OtherVersion)
        } else {
            None
        }
    }

    fn helps(&self) -> bool {
        self.status.info().is_some_and(|info| info.helping)
    }

    fn room(&self) -> f64 {
        self.status.info().map_or(0.0, HostInfo::room)
    }

    pub fn why_not(&self, cant: Cant) -> String {
        format!("{}: {}", self.host.display_name(), cant.words())
    }
}

/// The fastest with this model, of those that can, as measured on this user's own runs. One that hasn't
/// run it yet is judged by its memory, next to those that have. The first one listed, if it's even.
/// One that helps with a run is taken only if no other can: it makes way, but that run gets slower.
pub fn best<'a>(candidates: &'a [Candidate], need: &Need, speeds: &Speeds) -> Option<&'a Candidate> {
    let any = || fastest(candidates, need, speeds, |c| c.cant(need).is_none());
    to_help(candidates, need, speeds, false).or_else(any)
}

/// The same, to help with a run on another Mac. It's nobody's turn to make way for that. `part`: also
/// one that has no room for all of the model, because it can train some of its layers.
pub fn to_help<'a>(candidates: &'a [Candidate], need: &Need, speeds: &Speeds, part: bool) -> Option<&'a Candidate> {
    let cant = |c: &Candidate| if part { c.cant_take_part(need) } else { c.cant(need) };
    fastest(candidates, need, speeds, |c| !c.helps() && cant(c).is_none())
}

fn fastest<'a>(
    candidates: &'a [Candidate],
    need: &Need,
    speeds: &Speeds,
    may: impl Fn(&Candidate) -> bool,
) -> Option<&'a Candidate> {
    let measured = |c: &Candidate| speeds.of(&c.host.endpoint_id, need.base_model);
    let known: Vec<f64> = candidates.iter().filter_map(|c| Some(measured(c)? / c.room().max(1.0))).collect();
    let per_gb = if known.is_empty() { 1.0 } else { known.iter().sum::<f64>() / known.len() as f64 };
    let speed = |c: &Candidate| measured(c).unwrap_or(c.room() * per_gb);
    let able = candidates.iter().filter(|c| may(c));
    able.reduce(|best, next| if speed(next) > speed(best) { next } else { best })
}
