//! Paired hosts: their names and endpoint IDs in the settings, their keys in the Keychain
//! (SPEC-app-rent: Hosts).

use std::collections::{BTreeSet, HashMap, HashSet};
use std::sync::{Arc, Mutex};
use std::thread;
use std::time::{Duration, SystemTime, UNIX_EPOCH};

use serde::{Deserialize, Serialize};

use crate::connections::TheirMac;
use crate::group::ListedMac;
use crate::helpers::Changed;
use crate::keyfile;
use crate::pairing::PairingCode;
use crate::secrets::{SecretError, Secrets};
use crate::settings::Settings;
use crate::sync::LockExt;

/// A Mac that was on the list is remembered this long, in seconds: its name, and its key.
const FORGOTTEN_AFTER: f64 = 30.0 * 24.0 * 3600.0;

/// `GET /info` (SPEC-engine).
#[derive(Clone, Debug, PartialEq, Deserialize)]
pub struct HostInfo {
    pub chip: String,
    pub memory_gb: f64,
    pub macos: String,
    pub engine: String,
    pub busy: bool,
    pub on_battery: bool,
    /// The host refuses new jobs while on battery. Engines before this field always did.
    #[serde(default = "yes")]
    pub only_on_power: bool,
    /// Takes jobs on battery, but it's below 40%: new jobs are refused.
    #[serde(default)]
    pub battery_low: bool,
    pub max_model_gb: f64,
    /// PostLab's, there. Empty before 0.6.
    #[serde(default)]
    pub version: String,
    /// It's busy with a run of ours.
    #[serde(default)]
    pub yours: bool,
}

fn yes() -> bool {
    true
}

impl HostInfo {
    pub(crate) fn paused_for_battery(&self) -> bool {
        self.on_battery && self.only_on_power
    }
}

#[derive(Clone, Debug, PartialEq)]
pub enum HostStatus {
    Checking,
    Online(HostInfo),
    Offline(String),
    /// Its owner has turned sharing off.
    NotLending,
    /// The host answered, but not to this key (it was changed with New key).
    BadKey,
    /// Paired in 0.2, which reached hosts by address.
    PairAgain,
}

impl HostStatus {
    pub fn label(&self) -> &'static str {
        match self {
            Self::Checking => "Checking…",
            Self::Online(info) if info.busy => "Busy with a job",
            Self::Online(info) if info.paused_for_battery() => "On battery: not taking jobs",
            Self::Online(info) if info.battery_low => "Battery low: not taking jobs",
            Self::Online(info) if info.on_battery => "Available (on battery)",
            Self::Online(_) => "Available",
            Self::Offline(_) => "Offline",
            Self::NotLending => "Not lending",
            Self::BadKey => "Key not accepted: pair again",
            Self::PairAgain => "Pair again",
        }
    }

    pub fn info(&self) -> Option<&HostInfo> {
        if let Self::Online(info) = self { Some(info) } else { None }
    }

    pub fn is_busy(&self) -> bool {
        self.info().is_some_and(|info| info.busy)
    }

    pub fn can_take_jobs(&self) -> bool {
        self.info().is_some_and(|info| !info.busy && !info.paused_for_battery() && !info.battery_low)
    }
}

/// A paired host as the rest of the app reaches it: a localhost port that leads there
/// (SPEC-network), and its key.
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

/// Keeps a localhost port open to each host it's told to.
pub trait HostLinks: Send + Sync {
    fn keep(&self, endpoint_ids: BTreeSet<String>);
    /// None until the link is up. It stays the same while PostLab runs.
    fn port(&self, endpoint_id: &str) -> Option<u16>;
    fn path(&self, endpoint_id: &str) -> Option<HostPath>;
    /// Why there are no links, when they can't be made.
    fn problem(&self) -> Option<String>;
}

pub trait HostProbe: Send + Sync {
    fn status(&self, host: &HostConnection) -> HostStatus;
}

/// `/health` (no key), then `/info` (with the key).
pub struct HttpProbe(ureq::Agent);

impl Default for HttpProbe {
    fn default() -> Self {
        // The first request also connects to the host, which takes a few seconds through a relay.
        Self(loopback_agent(Duration::from_secs(10)))
    }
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

impl HostProbe for HttpProbe {
    fn status(&self, host: &HostConnection) -> HostStatus {
        #[derive(Deserialize)]
        struct Health {
            ok: bool,
        }
        let offline = |why: String| HostStatus::Offline(why);
        let base = host.base_url();
        let Ok(mut answer) = self.0.get(format!("{base}/v1/health")).call() else {
            return offline("Can't reach it. Is that Mac awake and online, with Share this Mac on?".into());
        };
        if answer.status() != 200 || !answer.body_mut().read_json::<Health>().is_ok_and(|h| h.ok) {
            return offline("The host gave an unexpected answer. Check both Macs run the same PostLab version.".into());
        }
        let request = self.0.get(format!("{base}/v1/info")).header("Authorization", format!("Bearer {}", host.key));
        match request.call() {
            Ok(answer) if answer.status() == 401 => HostStatus::BadKey,
            Ok(answer) if answer.status() != 200 => {
                offline(format!("The host answered with an error ({}).", answer.status().as_u16()))
            }
            Ok(mut answer) => match answer.body_mut().read_json() {
                Ok(info) => HostStatus::Online(info),
                Err(ureq::Error::Json(_)) => {
                    offline("The host has another version of PostLab. Update PostLab on both computers.".into())
                }
                Err(e) => offline(format!("The host stopped answering ({e}).")),
            },
            Err(e) => offline(format!("The host stopped answering ({e}).")),
        }
    }
}

/// A paired host. The key isn't here: it's in the Keychain, under `key_account`.
#[derive(Clone, Debug, Default, PartialEq, Serialize, Deserialize)]
pub struct SavedHost {
    /// An upper case UUID, as 0.2 made them: it names the key in the Keychain.
    pub id: String,
    /// None for a host paired in 0.2.
    pub endpoint_id: Option<String>,
    /// Given by the renter, or the chip and memory once the host has answered.
    pub name: Option<String>,
    /// Seconds since 1970.
    pub added_at: f64,
    /// What 0.2 saved instead of an endpoint ID, and the only name such a host has.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub old_address: Option<String>,
    /// It came from the list of Macs, not from a pairing code.
    #[serde(default, skip_serializing_if = "std::ops::Not::not")]
    pub listed: bool,
    /// It's off the list since then (seconds since 1970). It isn't shown, but keeps its name.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub away_since: Option<f64>,
    /// The PostLab it runs, as the list says; None for one that isn't on it.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub version: Option<String>,
    /// The connection whose Mac it is (SPEC-connections). Such a host needs no key.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub owner: Option<String>,
    #[serde(default, skip_serializing_if = "std::ops::Not::not")]
    pub not_lending: bool,
}

/// Goes where a program wants a key and a connection's Mac doesn't.
const NO_KEY: &str = "connected-so-no-key-needed";

impl SavedHost {
    fn new(id: String, endpoint_id: &str) -> Self {
        Self { id, endpoint_id: Some(endpoint_id.into()), added_at: now(), ..Self::default() }
    }

    fn key_account(&self) -> String {
        format!("rent-host-{}", self.id)
    }

    pub fn display_name(&self) -> String {
        let name = self.name.clone().or_else(|| self.old_address.clone());
        match &self.owner {
            Some(owner) => format!("{owner}'s {}", name.as_deref().unwrap_or("Mac")),
            None => name.unwrap_or_else(|| "New host".into()),
        }
    }
}

pub struct Hosts {
    settings: Settings,
    keys: Arc<dyn Secrets>,
    links: Arc<dyn HostLinks>,
    probe: Arc<dyn HostProbe>,
    changed: Changed,
    state: Mutex<State>,
}

#[derive(Default)]
struct State {
    statuses: HashMap<String, HostStatus>,
    connected: bool,
    /// Keys as the list last said them, by endpoint ID: those in the Keychain already.
    followed: HashMap<String, String>,
    /// Macs that aren't hosts any more, but still get a letter.
    also: BTreeSet<String>,
}

impl Hosts {
    pub fn new(
        settings: Settings,
        keys: Arc<dyn Secrets>,
        links: Arc<dyn HostLinks>,
        probe: Arc<dyn HostProbe>,
        changed: Changed,
    ) -> Self {
        Self { settings, keys, links, probe, changed, state: Mutex::default() }
    }

    /// Without the ones that are off the list.
    pub fn all(&self) -> Vec<SavedHost> {
        self.settings.get().hosts.into_iter().filter(|h| h.away_since.is_none()).collect()
    }

    pub fn get(&self, id: &str) -> Option<SavedHost> {
        self.all().into_iter().find(|h| h.id == id)
    }

    pub fn with_endpoint_id(&self, endpoint_id: &str) -> Option<SavedHost> {
        self.all().into_iter().find(|h| h.endpoint_id.as_deref() == Some(endpoint_id))
    }

    /// Links to every paired host from now on. Called once PostLab's Python is installed.
    pub fn connect(&self) {
        self.state.locked().connected = true;
        self.update_links();
    }

    /// Before quitting, so the helper isn't started again.
    pub fn disconnect(&self) {
        self.state.locked().connected = false;
        self.links.keep(BTreeSet::new());
    }

    fn update_links(&self) {
        if self.state.locked().connected {
            let mut wanted = self.state.locked().also.clone();
            wanted.extend(self.all().into_iter().filter_map(|h| h.endpoint_id));
            self.links.keep(wanted);
        }
    }

    pub fn status(&self, id: &str) -> Option<HostStatus> {
        if self.get(id)?.endpoint_id.is_none() {
            return Some(HostStatus::PairAgain);
        }
        let status = self.state.locked().statuses.get(id).cloned();
        match status {
            Some(HostStatus::Online(info)) => Some(HostStatus::Online(info)),
            _ if self.get(id)?.not_lending => Some(HostStatus::NotLending),
            status => status,
        }
    }

    pub fn path(&self, id: &str) -> Option<HostPath> {
        self.links.path(&self.get(id)?.endpoint_id?)
    }

    /// There's a way to it, as far as we know.
    pub fn is_linked(&self, id: &str) -> bool {
        self.get(id).and_then(|host| host.endpoint_id).is_some_and(|id| self.links.port(&id).is_some())
    }

    /// How many hosts have a link: when it grows, there's someone new to ask.
    pub fn linked_count(&self) -> usize {
        self.all().iter().filter_map(|h| h.endpoint_id.as_deref()).filter(|id| self.links.port(id).is_some()).count()
    }

    /// How many hosts we have a working connection to: when it shrinks, one of them may be gone.
    pub fn connected_count(&self) -> usize {
        self.all().iter().filter_map(|h| h.endpoint_id.as_deref()).filter(|id| self.links.path(id).is_some()).count()
    }

    /// Adds the host, or gives a known one its new key (after New key on the host). `replacing` is
    /// the 0.2 entry being paired again: it keeps its place in the list.
    pub fn add(
        &self,
        code: &PairingCode,
        name: Option<&str>,
        replacing: Option<&str>,
    ) -> Result<SavedHost, SecretError> {
        let known = self.settings.get().hosts.into_iter().find(|h| h.endpoint_id.as_ref() == Some(&code.endpoint_id));
        let mut host = known
            .unwrap_or_else(|| SavedHost::new(replacing.map_or_else(keyfile::uuid, str::to_string), &code.endpoint_id));
        (host.listed, host.away_since) = (false, None); // from now on it stays, whatever the list says
        if let Some(name) = name.and_then(cleaned) {
            host.name = Some(name);
        }
        self.keys.set(&host.key_account(), &code.key)?;
        self.settings.update(|s| match s.hosts.iter_mut().find(|h| h.id == host.id) {
            Some(known) => *known = host.clone(),
            None => s.hosts.push(host.clone()),
        });
        if let Some(old) = replacing.filter(|old| *old != host.id) {
            self.remove(old);
        }
        self.state.locked().statuses.insert(host.id.clone(), HostStatus::Checking);
        self.update_links();
        (self.changed)();
        Ok(host)
    }

    /// Makes the hosts those on the list, plus the ones paired by hand. A Mac that's off the list
    /// stays while `in_use` says one of our jobs is there.
    pub fn follow(&self, listed: &[ListedMac], in_use: impl Fn(&str) -> bool) {
        let before = self.settings.get().hosts;
        let mut ids = HashMap::new();
        for ListedMac { code, .. } in listed {
            let known = before.iter().find(|h| h.endpoint_id.as_ref() == Some(&code.endpoint_id));
            let host = known.cloned().unwrap_or_else(|| SavedHost::new(keyfile::uuid(), &code.endpoint_id));
            // The key first, so nobody asks a host without one. A Mac whose key can't be saved is
            // left as it was.
            if self.state.locked().followed.get(&code.endpoint_id) != Some(&code.key) {
                if self.keys.set(&host.key_account(), &code.key).is_err() {
                    continue;
                }
                let mut state = self.state.locked();
                state.followed.insert(code.endpoint_id.clone(), code.key.clone());
                state.statuses.insert(host.id.clone(), HostStatus::Checking);
            }
            ids.insert(code.endpoint_id.as_str(), host.id);
        }
        let update = |hosts: &mut Vec<SavedHost>| {
            for ListedMac { code, version } in listed {
                let Some(id) = ids.get(code.endpoint_id.as_str()) else { continue };
                let known = hosts.iter().position(|h| h.endpoint_id.as_ref() == Some(&code.endpoint_id));
                let place = known.unwrap_or_else(|| {
                    hosts.push(SavedHost { listed: true, ..SavedHost::new(id.clone(), &code.endpoint_id) });
                    hosts.len() - 1
                });
                (hosts[place].away_since, hosts[place].version) = (None, Some(version.clone()));
            }
            for host in hosts.iter_mut().filter(|h| h.listed && h.away_since.is_none()) {
                let endpoint_id = host.endpoint_id.as_deref().unwrap_or_default();
                if !listed.iter().any(|mac| mac.code.endpoint_id == endpoint_id) && !in_use(endpoint_id) {
                    host.away_since = Some(now());
                }
            }
        };
        let mut after = before.clone();
        update(&mut after);
        if after != before {
            self.settings.update(|s| update(&mut s.hosts));
            self.update_links();
            (self.changed)();
        }
        let long_gone = |h: &&SavedHost| h.away_since.is_some_and(|since| now() - since > FORGOTTEN_AFTER);
        for host in after.iter().filter(long_gone) {
            self.remove(&host.id);
        }
    }

    /// Makes the hosts exactly the Macs of my connections. `also`: Macs that a letter still has to
    /// get to, whoever's they are by now.
    pub fn follow_connections(&self, macs: &[TheirMac], also: BTreeSet<String>) {
        let update = |hosts: &mut Vec<SavedHost>| {
            for TheirMac { id, owner, lending } in macs {
                let id = id.to_string();
                let known = hosts.iter().position(|h| h.endpoint_id.as_ref() == Some(&id));
                let place = known.unwrap_or_else(|| {
                    hosts.push(SavedHost::new(keyfile::uuid(), &id));
                    hosts.len() - 1
                });
                let host = &mut hosts[place];
                (host.listed, host.away_since, host.version) = (true, None, None);
                (host.owner, host.not_lending) = (Some(owner.clone()), !lending);
            }
            for host in hosts.iter_mut().filter(|h| h.away_since.is_none()) {
                if !macs.iter().any(|mac| Some(mac.id.to_string()) == host.endpoint_id) {
                    // Also those paired by hand, or from 0.5's list.
                    (host.listed, host.away_since) = (true, Some(now()));
                }
            }
            hosts.retain(|h| h.away_since.is_none_or(|since| now() - since < FORGOTTEN_AFTER));
        };
        let before = self.settings.get().hosts;
        let mut after = before.clone();
        update(&mut after);
        let more = std::mem::replace(&mut self.state.locked().also, also.clone()) != also;
        if after == before && !more {
            return;
        }
        if after != before {
            for gone in before.iter().filter(|h| h.owner.is_none()) {
                let _ = self.keys.delete(&gone.key_account());
            }
            self.settings.update(|s| s.hosts = after);
        }
        self.update_links();
        (self.changed)();
    }

    /// An empty name goes back to the chip and memory.
    pub fn rename(&self, id: &str, name: &str) {
        self.settings.update(|s| {
            if let Some(host) = s.hosts.iter_mut().find(|h| h.id == id) {
                host.name = cleaned(name);
            }
        });
        let status = self.state.locked().statuses.get(id).cloned();
        if let Some(HostStatus::Online(info)) = status {
            self.name_after_chip(id, &info);
        }
        (self.changed)();
    }

    pub fn remove(&self, id: &str) {
        let Some(host) = self.settings.get().hosts.into_iter().find(|h| h.id == id) else { return };
        let _ = self.keys.delete(&host.key_account());
        self.settings.update(|s| s.hosts.retain(|h| h.id != id));
        {
            let mut state = self.state.locked();
            state.statuses.remove(id);
            state.followed.remove(host.endpoint_id.as_deref().unwrap_or_default());
        }
        self.update_links();
        (self.changed)();
    }

    /// The way to the host, for launching jobs; None if its key is gone or its link isn't up.
    pub fn connection(&self, id: &str) -> Option<HostConnection> {
        let host = self.get(id)?;
        let endpoint_id = host.endpoint_id.clone()?;
        let port = self.links.port(&endpoint_id)?;
        Some(HostConnection { endpoint_id, port, key: self.key(&host)? })
    }

    fn key(&self, host: &SavedHost) -> Option<String> {
        if host.owner.is_some() {
            return Some(NO_KEY.into());
        }
        self.keys.get(&host.key_account()).ok().flatten().filter(|key| !key.is_empty())
    }

    /// Asks every host at once, and returns when all have answered or timed out.
    pub fn refresh(&self) {
        thread::scope(|scope| {
            for host in self.all().into_iter().filter(|h| h.endpoint_id.is_some()) {
                scope.spawn(move || self.set_status(&host.id, self.ask(&host)));
            }
        });
    }

    fn ask(&self, host: &SavedHost) -> HostStatus {
        if let Some(connection) = self.connection(&host.id) {
            self.probe.status(&connection)
        } else if self.key(host).is_none() {
            HostStatus::BadKey
        } else {
            self.links.problem().map_or(HostStatus::Checking, HostStatus::Offline)
        }
    }

    fn set_status(&self, id: &str, status: HostStatus) {
        if self.get(id).is_none() {
            return; // removed while we were asking
        }
        if let HostStatus::Online(info) = &status {
            self.name_after_chip(id, info);
        }
        let before = self.state.locked().statuses.insert(id.into(), status.clone());
        if before != Some(status) {
            (self.changed)();
        }
    }

    fn name_after_chip(&self, id: &str, info: &HostInfo) {
        let base = format!("{}, {} GB", info.chip, info.memory_gb.round());
        self.settings.update(|s| {
            let owner = s.hosts.iter().find(|h| h.id == id).and_then(|h| h.owner.clone());
            let same = s.hosts.iter().filter(|h| h.owner == owner); // it's called "Rahul's …"
            let taken: HashSet<String> = same.filter_map(|h| h.name.clone()).collect();
            if let Some(host) = s.hosts.iter_mut().find(|h| h.id == id && h.name.is_none()) {
                let numbered = (2..).map(|n| format!("{base} ({n})"));
                host.name = std::iter::once(base.clone()).chain(numbered).find(|name| !taken.contains(name));
            }
        });
    }
}

fn cleaned(name: &str) -> Option<String> {
    Some(name.trim()).filter(|name| !name.is_empty()).map(str::to_string)
}

pub(crate) fn now() -> f64 {
    SystemTime::now().duration_since(UNIX_EPOCH).unwrap_or_default().as_secs_f64()
}
