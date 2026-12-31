//! The Macs of my connections: which there are, and how each is doing (SPEC-connections).

use std::collections::{BTreeMap, BTreeSet, HashMap, HashSet};
use std::sync::{Arc, Mutex};
use std::time::{Duration, SystemTime, UNIX_EPOCH};

use serde::{Deserialize, Serialize};

use crate::connections::TheirMac;
use crate::habits::Tends;
use crate::helpers::Changed;
use crate::identity::Id;
use crate::keyfile;
use crate::settings::Settings;
use crate::sync::LockExt;
use crate::words::MODELS;

/// Whose Mac it was is remembered this long, in seconds, so it returns with its number.
const FORGOTTEN_AFTER: f64 = 30.0 * 24.0 * 3600.0;
/// When a Mac was last there is saved this often, in seconds.
const SEEN_EVERY: f64 = 3600.0;

/// What a Mac says about itself to one of its connections, while it's shared (SPEC-connections).
#[derive(Clone, Debug, PartialEq, Serialize, Deserialize)]
pub struct HostInfo {
    pub chip: String,
    pub memory_gb: f64,
    pub macos: String,
    pub busy: bool,
    pub on_battery: bool,
    /// It refuses new jobs while on battery.
    pub only_on_power: bool,
    /// Takes jobs on battery, but it's below 40%: new jobs are refused.
    pub battery_low: bool,
    /// What its owner lends at most.
    pub max_model_gb: f64,
    /// What's free of that now.
    pub room_gb: f64,
    /// Its owner is away.
    pub available: bool,
    /// PostLab's, there.
    pub version: String,
    /// It's busy with a run of ours.
    pub yours: bool,
    /// It helps with a run on another Mac. Any job takes its place at once, so it isn't busy.
    #[serde(default)]
    pub helping: bool,
    /// How likely it's still available in an hour, from 0 to 1.
    #[serde(default = "likely")]
    pub stays: f64,
    /// Hours that it worked for others in the last 7 days.
    #[serde(default)]
    pub helped_h: f64,
    /// GB of each model that are on it already.
    #[serde(default)]
    pub has_gb: BTreeMap<String, f64>,
}

fn likely() -> f64 {
    Tends::default().stays
}

/// More than any Mac has.
const MOST_GB: f64 = 4096.0;

impl HostInfo {
    /// As somebody else's Mac says it, fit to be shown: short, on one line, with sensible numbers.
    pub(crate) fn from_afar(state: serde_json::Value) -> Option<Self> {
        let info: Self = serde_json::from_value(state).ok()?;
        let plain = |text: String| {
            text.chars().filter(|c| c.is_alphanumeric() || " .,-_()".contains(*c)).take(40).collect::<String>()
        };
        Some(Self {
            chip: plain(info.chip),
            macos: plain(info.macos),
            version: plain(info.version),
            memory_gb: info.memory_gb.clamp(0.0, MOST_GB),
            max_model_gb: info.max_model_gb.clamp(0.0, MOST_GB),
            room_gb: info.room_gb.clamp(0.0, MOST_GB),
            stays: info.stays.clamp(0.0, 1.0),
            helped_h: info.helped_h.clamp(0.0, 7.0 * 24.0),
            has_gb: info.has_gb.into_iter().filter(|(id, _)| MODELS.iter().any(|model| model.id == id)).collect(),
            ..info
        })
    }

    /// What a job may have there now.
    pub fn room(&self) -> f64 {
        self.room_gb.min(self.max_model_gb)
    }

    pub(crate) fn paused_for_battery(&self) -> bool {
        self.on_battery && self.only_on_power
    }
}

#[derive(Clone, Debug, PartialEq)]
pub enum HostStatus {
    Online(HostInfo),
    /// Off, asleep, without internet, or not shared. It doesn't say which.
    Offline,
}

impl HostStatus {
    pub fn label(&self) -> &'static str {
        match self {
            Self::Online(info) if info.busy => "Training",
            Self::Online(info) if info.helping => "Helping with a run",
            Self::Online(info) if info.paused_for_battery() => "On battery",
            Self::Online(info) if info.battery_low => "Battery low",
            Self::Online(info) if !info.available => "Not available",
            Self::Online(info) if info.on_battery => "Idle (on battery)",
            Self::Online(_) => "Idle",
            Self::Offline => "Offline",
        }
    }

    pub fn info(&self) -> Option<&HostInfo> {
        if let Self::Online(info) = self { Some(info) } else { None }
    }

    pub fn is_busy(&self) -> bool {
        self.info().is_some_and(|info| info.busy)
    }

    pub fn can_take_jobs(&self) -> bool {
        self.info().is_some_and(|info| !info.busy && info.available && !info.paused_for_battery() && !info.battery_low)
    }
}

/// A Mac as the rest of the app reaches it: a localhost port that leads there (SPEC-network).
/// `key` only matters to an engine on this Mac: a connection's knows who's calling.
#[derive(Clone, PartialEq, Eq)]
pub struct HostConnection {
    pub endpoint_id: String,
    pub port: u16,
    pub key: String,
}

impl HostConnection {
    pub fn base_url(&self) -> String {
        format!("http://127.0.0.1:{}", self.port)
    }
}

/// Without the key, so it can't end up in a log.
impl std::fmt::Debug for HostConnection {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        write!(f, "HostConnection({}, port {})", self.endpoint_id, self.port)
    }
}

/// How a host is being reached right now.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum PathKind {
    Direct,
    Relay,
}

impl PathKind {
    pub fn named(name: &str) -> Option<Self> {
        match name {
            "direct" => Some(Self::Direct),
            "relay" => Some(Self::Relay),
            _ => None,
        }
    }
}

#[derive(Clone, Copy, Debug, PartialEq)]
pub struct HostPath {
    pub kind: PathKind,
    pub rtt_ms: Option<f64>,
}

/// The ways to other Macs.
pub trait HostLinks: Send + Sync {
    /// A localhost port for each of these engines, and for no others.
    fn keep(&self, endpoint_ids: BTreeSet<String>);
    /// None until the link is up. It stays the same while PostLab runs.
    fn port(&self, endpoint_id: &str) -> Option<u16>;
    /// How a Mac we know is reached. None: it isn't there.
    fn path(&self, mac: &Id) -> Option<HostPath>;
    /// What it last said about itself. None: it isn't there, or not shared.
    fn state(&self, mac: &Id) -> Option<HostInfo>;
}

/// For servers on this Mac only: no proxy, and error answers are answers. A new connection for each
/// question: the engine closes idle ones after 5 s, just when we'd ask the next.
pub(crate) fn loopback_agent(timeout: Duration) -> ureq::Agent {
    ureq::Agent::config_builder()
        .timeout_global(Some(timeout))
        .http_status_as_error(false)
        .proxy(None)
        .max_redirects(0)
        .max_idle_connections(0)
        .build()
        .into()
}

/// A connection's Mac.
#[derive(Clone, Debug, Default, PartialEq, Serialize, Deserialize)]
pub struct SavedHost {
    pub id: String,
    pub endpoint_id: String,
    /// Its chip and memory, once it has said so.
    pub name: Option<String>,
    /// Whose it is.
    #[serde(default)]
    pub owner: String,
    /// When it was last there, about, in seconds since 1970.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub seen: Option<f64>,
    /// It's nobody's I'm connected with since then. It isn't shown.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub away_since: Option<f64>,
}

/// Goes where a program wants a key and a connection's Mac doesn't.
const NO_KEY: &str = "connected-so-no-key-needed";

impl SavedHost {
    /// "Apple M1 Pro, 16 GB".
    pub fn mac(&self) -> &str {
        self.name.as_deref().unwrap_or("Mac")
    }

    pub fn display_name(&self) -> String {
        format!("{}'s {}", self.owner, self.mac())
    }
}

pub struct Hosts {
    settings: Settings,
    links: Arc<dyn HostLinks>,
    changed: Changed,
    state: Mutex<State>,
}

#[derive(Default)]
struct State {
    /// What each engine's Mac is known by, which is another ID.
    uses: HashMap<String, Id>,
    /// Those that were there at the last look.
    online: BTreeSet<String>,
}

impl Hosts {
    pub fn new(settings: Settings, links: Arc<dyn HostLinks>, changed: Changed) -> Self {
        Self { settings, links, changed, state: Mutex::default() }
    }

    /// Without those of people I'm not connected with any more.
    pub fn all(&self) -> Vec<SavedHost> {
        self.settings.get().hosts.into_iter().filter(|h| h.away_since.is_none()).collect()
    }

    pub fn get(&self, id: &str) -> Option<SavedHost> {
        self.all().into_iter().find(|h| h.id == id)
    }

    pub fn with_endpoint_id(&self, endpoint_id: &str) -> Option<SavedHost> {
        self.all().into_iter().find(|h| h.endpoint_id == endpoint_id)
    }

    fn update_links(&self) {
        self.links.keep(self.all().into_iter().map(|h| h.endpoint_id).collect());
    }

    pub fn status(&self, id: &str) -> Option<HostStatus> {
        let host = self.get(id)?;
        Some(self.uses(&host).and_then(|mac| self.links.state(&mac)).map_or(HostStatus::Offline, HostStatus::Online))
    }

    pub fn path(&self, id: &str) -> Option<HostPath> {
        self.links.path(&self.uses(&self.get(id)?)?)
    }

    fn uses(&self, host: &SavedHost) -> Option<Id> {
        self.state.locked().uses.get(&host.endpoint_id).copied()
    }

    /// Makes the hosts exactly the Macs of my connections.
    pub fn follow_connections(&self, macs: &[TheirMac]) {
        let update = |hosts: &mut Vec<SavedHost>| {
            for TheirMac { id, owner, .. } in macs {
                let id = id.to_string();
                let known = hosts.iter().position(|h| h.endpoint_id == id);
                let place = known.unwrap_or_else(|| {
                    hosts.push(SavedHost { id: keyfile::uuid(), endpoint_id: id, ..SavedHost::default() });
                    hosts.len() - 1
                });
                let host = &mut hosts[place];
                (host.owner, host.away_since) = (owner.clone(), None);
            }
            for host in hosts.iter_mut().filter(|h| h.away_since.is_none()) {
                if !macs.iter().any(|mac| mac.id.to_string() == host.endpoint_id) {
                    host.away_since = Some(now());
                }
            }
            hosts.retain(|h| h.away_since.is_none_or(|since| now() - since < FORGOTTEN_AFTER));
        };
        let before = self.settings.get().hosts;
        let mut after = before.clone();
        update(&mut after);
        let uses: HashMap<_, _> = macs.iter().map(|mac| (mac.id.to_string(), mac.uses)).collect();
        let more = {
            let mut state = self.state.locked();
            let same = state.uses == uses;
            state.uses = uses;
            !same
        };
        if after == before && !more {
            return;
        }
        if after != before {
            self.settings.update(|s| s.hosts = after);
        }
        self.update_links();
        (self.changed)();
    }

    /// The way to the host, for launching jobs; None if its link isn't up.
    pub fn connection(&self, id: &str) -> Option<HostConnection> {
        let endpoint_id = self.get(id)?.endpoint_id;
        let port = self.links.port(&endpoint_id)?;
        Some(HostConnection { endpoint_id, port, key: NO_KEY.into() })
    }

    /// Notes what they're called, and when they were last there. True if one has come online since the
    /// last look.
    pub fn look(&self) -> bool {
        let mut online = BTreeSet::new();
        for host in self.all() {
            if let Some(HostStatus::Online(info)) = self.status(&host.id) {
                self.note_seen(&host.id, &info);
                online.insert(host.id);
            }
        }
        let before = std::mem::replace(&mut self.state.locked().online, online.clone());
        if !before.is_subset(&online) {
            self.settings.update(|s| {
                let gone = |host: &&mut SavedHost| before.contains(&host.id) && !online.contains(&host.id);
                s.hosts.iter_mut().filter(gone).for_each(|host| host.seen = Some(now()));
            });
        }
        !online.is_subset(&before)
    }

    /// Its name after its chip, the first time, and that it was there just now.
    fn note_seen(&self, id: &str, info: &HostInfo) {
        let known = |h: &SavedHost| h.name.is_some() && h.seen.is_some_and(|seen| now() - seen < SEEN_EVERY);
        if self.get(id).is_none_or(|host| known(&host)) {
            return;
        }
        let base = format!("{}, {} GB", info.chip, info.memory_gb.round());
        self.settings.update(|s| {
            let owner = s.hosts.iter().find(|h| h.id == id).map(|h| h.owner.clone());
            let same = s.hosts.iter().filter(|h| Some(&h.owner) == owner.as_ref()); // it's called "Rahul's …"
            let taken: HashSet<String> = same.filter_map(|h| h.name.clone()).collect();
            let Some(host) = s.hosts.iter_mut().find(|h| h.id == id) else { return };
            host.seen = Some(now());
            if host.name.is_none() {
                let numbered = (2..).map(|n| format!("{base} ({n})"));
                host.name = std::iter::once(base.clone()).chain(numbered).find(|name| !taken.contains(name));
            }
        });
    }
}

pub(crate) fn now() -> f64 {
    SystemTime::now().duration_since(UNIX_EPOCH).unwrap_or_default().as_secs_f64()
}
