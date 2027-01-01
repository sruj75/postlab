//! Sharing this Mac (SPEC-app-host): the "Share this Mac" switch runs the engine, and the engine's
//! log lines say what job, if any, is running.

use std::collections::BTreeMap;
use std::sync::mpsc::{self, RecvTimeoutError, Sender};
use std::sync::{Arc, Mutex, MutexGuard};
use std::thread;
use std::time::{Duration, Instant};

use serde::Serialize;
use serde_json::json;

use crate::applog;
use crate::args;
use crate::events::EngineEvent;
use crate::habits::{Habits, Tends};
use crate::helpers::{Changed, Helpers};
use crate::hosts::{HostConnection, loopback_agent, now};
use crate::keyfile;
use crate::power::{PowerSource, PowerState, SleepBlocker};
use crate::process::ProcessFailure;
use crate::secrets::{Secrets, load_or_create};
use crate::settings::Settings;
use crate::spare::{self, Owner, Spare};
use crate::sync::LockExt;

pub const PORT: u16 = 8790;
const KEY_ACCOUNT: &str = "host-key";
/// The secret half of this Mac's endpoint ID. Kept for good: connections know this Mac by it.
pub const IDENTITY_ACCOUNT: &str = "host-identity";

/// Taking jobs on battery ("Only when plugged in" off) stops a job at 30% and takes new ones from
/// 40% (the engine's own check, SPEC-engine: Power), so one doesn't start only to stop minutes later.
const STOP_AT_PERCENT: u32 = 30;
const START_FROM_PERCENT: u32 = 40;

/// An engine that was told its owner is back, and still has somebody's run after this long, is
/// ended: a big group of examples can take longer than the 10 seconds we promise.
const MAKES_WAY_WITHIN: Duration = Duration::from_secs(7);

/// Why the host side ended a session; the engine tells the renter (SPEC-engine: DELETE).
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum StopReason {
    StoppedByHost,
    OnBattery,
    LowBattery,
}

impl StopReason {
    fn code(self) -> &'static str {
        match self {
            Self::StoppedByHost => "stopped_by_host",
            Self::OnBattery => "on_battery",
            Self::LowBattery => "low_battery",
        }
    }
}

/// The calls the host side makes to its own engine.
pub trait EngineClient: Send + Sync {
    fn delete_session(&self, session: &str, key: &str, port: u16, reason: StopReason) -> Result<(), String>;
    /// What others can have of this Mac from now on. If nothing, their run on it ends at once.
    fn set_offer(&self, offer: Offer, key: &str, port: u16) -> Result<(), String>;
    /// All who may use this Mac: each of their Macs' IDs, and whose it is.
    fn set_people(&self, people: &People, key: &str, port: u16) -> Result<(), String>;
}

/// (SPEC-planner: What a laptop offers)
#[derive(Clone, Copy, Debug, PartialEq)]
pub struct Offer {
    /// Its owner is away.
    pub available: bool,
    pub room_gb: f64,
}

/// A Mac's ID: its person's.
pub type People = BTreeMap<String, String>;

/// Only the Macs of `people` get in, and they need no key (SPEC-connections).
#[derive(Clone)]
pub struct ForConnections {
    pub people: Arc<dyn Fn() -> People + Send + Sync>,
}

/// Talks to the engine on 127.0.0.1, where it always listens.
pub struct LocalEngine;

impl EngineClient for LocalEngine {
    /// The reason makes the engine answer the renter's next call with `410 stopped_by_host` or
    /// `503 on_battery`/`low_battery`, instead of a 404 its auto-resume would treat as a lost session.
    /// The battery ones only pause the job: the engine keeps its saves.
    fn delete_session(&self, session: &str, key: &str, port: u16, reason: StopReason) -> Result<(), String> {
        // Engine IDs look like `s_1a2b3c`; anything else could reach another path, so refuse it.
        if session.is_empty() || !session.bytes().all(|b| b.is_ascii_alphanumeric() || b == b'-' || b == b'_') {
            return Err("the job has a name PostLab doesn't know".into());
        }
        let url = format!("http://127.0.0.1:{port}/v1/sessions/{session}?reason={}", reason.code());
        // The engine answers once the step in flight is done (queued calls fail right away), which
        // on a big model can take a while. It's loopback, so a long timeout costs nothing.
        let answer = loopback_agent(Duration::from_secs(120))
            .delete(url)
            .header("Authorization", format!("Bearer {key}"))
            .call()
            .map_err(|e| e.to_string())?;
        match answer.status().as_u16() {
            200..300 | 404 | 410 => Ok(()), // the last two: it had already ended, which is what we wanted
            status => Err(format!("the engine answered with an error ({status})")),
        }
    }

    fn set_offer(&self, offer: Offer, key: &str, port: u16) -> Result<(), String> {
        tell("offer", &json!({ "available": offer.available, "room_gb": offer.room_gb }), key, port)
    }

    fn set_people(&self, people: &People, key: &str, port: u16) -> Result<(), String> {
        tell("people", &json!({ "macs": people }), key, port)
    }
}

fn tell(what: &str, said: &serde_json::Value, key: &str, port: u16) -> Result<(), String> {
    let answer = loopback_agent(Duration::from_secs(10))
        .put(format!("http://127.0.0.1:{port}/v1/{what}"))
        .header("Authorization", format!("Bearer {key}"))
        .send_json(said)
        .map_err(|e| e.to_string())?;
    let status = answer.status();
    if status.is_success() { Ok(()) } else { Err(format!("the engine answered with an error ({status})")) }
}

#[derive(Clone, Debug, PartialEq, Eq)]
pub enum Status {
    Off,
    Starting,
    Available,
    /// It would be, if its owner weren't using it.
    WhileAway,
    Training,
    /// It helps with a run on another Mac, and makes way for any job.
    Helping,
    /// The friend's job is trained; they have yet to finish it.
    Trained,
    /// On battery with "Only when plugged in" on: the engine refuses jobs.
    Paused,
    /// On battery with it off, but below 40%: the engine refuses jobs.
    LowBattery,
    /// It would take jobs, but nobody can reach it.
    NoInternet,
    Error(String),
}

/// How each state reads, in the window and in the menu (SPEC-app-window).
impl Status {
    pub fn title(&self) -> &'static str {
        match self {
            Self::Off => "Not lending",
            Self::Starting => "Starting…",
            Self::Available => "Ready for a job",
            Self::WhileAway => "Ready once you're away",
            Self::Training => "In use",
            Self::Helping => "Helping with a run",
            Self::Trained => "Done: waiting for your friend to finish",
            Self::Paused => "Paused: on battery",
            Self::LowBattery => "Paused: battery low",
            Self::NoInternet => "No internet connection",
            Self::Error(_) => "Sharing stopped",
        }
    }

    pub fn detail(&self) -> &str {
        match self {
            Self::Off => "Your connections can't use this Mac. You can still use theirs.",
            Self::Starting => "This takes a few seconds.",
            Self::Available => "Your connections can use it. Once you're back, it's all yours within seconds.",
            Self::WhileAway => "Your connections can use it when you haven't touched it for 5 minutes.",
            Self::Training => "A connection's run is on this Mac, which stays awake until it ends.",
            Self::Helping => {
                "It helps with a connection's run on another Mac. Any job can still have this Mac at once."
            }
            Self::Trained => {
                "The training is over. This Mac is free once your friend presses Finish, or after 30 minutes without use."
            }
            Self::Paused => "Plug in to take jobs, or allow jobs on battery under Limits.",
            Self::LowBattery => "Plug in to take jobs.",
            Self::NoInternet => "Nobody can reach this Mac right now. It's ready again once the connection is back.",
            Self::Error(message) => message,
        }
    }

    /// The navigation's badge.
    pub fn badge(&self) -> Option<&'static str> {
        match self {
            Self::Off => None,
            Self::Starting | Self::Available | Self::WhileAway | Self::NoInternet => Some("On"),
            Self::Training => Some("Training"),
            Self::Helping => Some("Helping"),
            Self::Trained => Some("Done"),
            Self::Paused | Self::LowBattery => Some("Paused"),
            Self::Error(_) => Some("Error"),
        }
    }

    /// The menu bar's, for a glance: bright while this Mac takes jobs, grey while it doesn't.
    pub fn icon(&self) -> Icon {
        match self {
            Self::Available | Self::Trained => Icon::Online,
            Self::Training | Self::Helping => Icon::Training,
            Self::Off | Self::Starting | Self::WhileAway | Self::Paused | Self::LowBattery | Self::NoInternet => {
                Icon::Away
            }
            Self::Error(_) => Icon::Error,
        }
    }
}

/// What the menu bar icon can show. The menu says more, in words.
#[derive(Clone, Copy, Debug, PartialEq, Eq, Serialize)]
pub enum Icon {
    Online,
    Training,
    Away,
    Error,
}

/// Whether a friend can reach this Mac, while it's shared.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Reach {
    Connecting,
    Reachable,
    Offline,
}

/// A friend's job on this Mac. Times are seconds since 1970.
#[derive(Clone, Debug, PartialEq)]
pub struct FriendsJob {
    pub session_id: String,
    pub base_model: String,
    pub started_at: f64,
    pub step: u32,
    pub tokens: u64,
    pub loss: Option<f64>,
    pub memory_gb: f64,
    /// When the last step finished (or the job started).
    pub last_activity: f64,
    /// The finished adapter is saved, and no step came after it.
    pub trained: bool,
    /// Whose it is, by their ID.
    pub owner: Option<String>,
    /// It helps with a run on another Mac: writes answers, or trains a share. Nothing is lost when it ends.
    pub helping: bool,
}

impl FriendsJob {
    fn new(session_id: &str, base_model: &str) -> Self {
        Self {
            session_id: session_id.into(),
            base_model: base_model.into(),
            started_at: now(),
            step: 0,
            tokens: 0,
            loss: None,
            memory_gb: 0.0,
            last_activity: now(),
            trained: false,
            owner: None,
            helping: false,
        }
    }
}

/// All there is to show about sharing. No keys.
#[derive(Clone, Debug, PartialEq)]
pub struct Snapshot {
    pub status: Status,
    /// The switch: on also while it's paused, or still starting.
    pub on: bool,
    /// Others can use it, or could once it's idle or plugged in.
    pub lending: bool,
    pub job: Option<FriendsJob>,
    /// A friend's job is about to start: its model is loading.
    pub loading: bool,
    /// What others can have of it now.
    pub offer: Offer,
    pub tends: Tends,
    pub reach: Option<Reach>,
    pub endpoint_id: Option<String>,
    pub relay: Option<String>,
    pub power: PowerState,
    pub has_battery: bool,
    pub battery_percent: Option<u32>,
    /// Too low to start a job.
    pub battery_low: bool,
    /// "Keep the lid open…", shown once, the first time sharing is turned on on a MacBook.
    pub lid_notice: bool,
    /// Settings changed during a job: applied (engine restart) once the job ends.
    pub settings_pending: bool,
    /// A problem that didn't stop the engine, e.g. Stop job failing.
    pub notice: Option<String>,
}

#[derive(Clone)]
pub struct Sharing(Arc<Inner>);

pub struct Parts {
    pub helpers: Helpers,
    pub keys: Arc<dyn Secrets>,
    pub settings: Settings,
    pub memory_gb: f64,
    pub client: Arc<dyn EngineClient>,
    pub power: Arc<dyn PowerSource>,
    pub spare: Arc<dyn Spare>,
    pub habits: Habits,
    pub look_every: Duration,
    pub sleep: Arc<dyn SleepBlocker>,
    /// How long "Connecting…" lasts before it's called no internet: changing networks takes a moment.
    pub offline_after: Duration,
    pub connections: ForConnections,
    pub changed: Changed,
}

struct Inner {
    parts: Parts,
    state: Mutex<State>,
    /// Switching and restarts run one after another, never interleaved.
    transitions: Sender<Transition>,
    look_now: Sender<()>,
}

enum Transition {
    Launch,
    Shutdown,
    /// Applies changed settings, if the engine is up.
    Restart,
    /// The same, and at once: whatever that engine does is over.
    Cut,
    /// Only when there's no job, and says whether it did.
    ShutdownIfIdle(Sender<bool>),
}

#[derive(Clone, Debug, PartialEq, Eq)]
enum Engine {
    Off,
    Starting,
    Running,
    Error(String),
}

struct State {
    engine: Engine,
    /// The running engine's process.
    pid: Option<u32>,
    /// Bumped on every start and stop, so lines from an engine we've let go of are ignored.
    generation: u64,
    port: Option<u16>,
    key: Option<String>,
    /// Who the running engine lets in.
    told: Option<People>,
    /// What it was told others can have. Before that, nobody is let in.
    offered: Option<Offer>,
    tends: Tends,
    /// Since when it should be rid of somebody's run.
    makes_way: Option<Instant>,
    /// The settings the running engine got, to tell whether a change needs a restart.
    launched_with: Option<Vec<String>>,
    job: Option<FriendsJob>,
    loading: bool,
    /// What's loading is somebody else's.
    loading_theirs: bool,
    power: PowerState,
    battery_percent: Option<u32>,
    /// The job a battery stop was sent for, so it's sent once per unplug or low battery.
    battery_stop_sent: Option<String>,
    reach: Option<Reach>,
    /// Bumped when we get online or stop, so an old timer can't say we're offline.
    reach_timer: u64,
    endpoint_id: Option<String>,
    relay: Option<String>,
    lid_notice: bool,
    settings_pending: bool,
    notice: Option<String>,
}

impl Snapshot {
    /// Somebody's run that's here. Helping with one isn't that.
    pub fn run(&self) -> Option<&FriendsJob> {
        self.job.as_ref().filter(|job| !job.helping)
    }

    /// Or about to be here.
    pub fn has_run(&self) -> bool {
        self.loading || self.run().is_some()
    }
}

impl State {
    /// Ending the engine now would lose something.
    fn has_run(&self) -> bool {
        self.loading || self.job.as_ref().is_some_and(|job| !job.helping)
    }

    fn is_working(&self) -> bool {
        self.job.is_some() || self.loading
    }

    fn forget_engine(&mut self, engine: Engine) {
        self.engine = engine;
        self.pid = None;
        self.told = None;
        self.offered = None;
        self.makes_way = None;
        self.launched_with = None;
        self.job = None;
        self.loading = false;
        self.port = None;
        self.forget_network();
    }

    fn forget_network(&mut self) {
        self.reach_timer += 1;
        self.reach = None;
        self.endpoint_id = None;
        self.relay = None;
    }
}

impl Sharing {
    pub fn new(parts: Parts) -> Self {
        let (transitions, queue) = mpsc::channel();
        let (look_now, now) = mpsc::channel();
        let state = Mutex::new(State {
            engine: Engine::Off,
            pid: None,
            generation: 0,
            port: None,
            key: None,
            told: None,
            offered: None,
            tends: Tends::default(),
            makes_way: None,
            launched_with: None,
            job: None,
            loading: false,
            loading_theirs: false,
            power: parts.power.state(),
            battery_percent: parts.power.battery_percent(),
            battery_stop_sent: None,
            reach: None,
            reach_timer: 0,
            endpoint_id: None,
            relay: None,
            lid_notice: false,
            settings_pending: false,
            notice: None,
        });
        let sharing = Self(Arc::new(Inner { parts, state, transitions, look_now }));
        let weak = Arc::downgrade(&sharing.0);
        thread::spawn(move || {
            for transition in queue {
                let Some(inner) = weak.upgrade() else { return };
                Self(inner).perform(transition);
            }
        });
        let (weak, every) = (Arc::downgrade(&sharing.0), sharing.0.parts.look_every);
        thread::spawn(move || {
            let mut owner = Owner::default();
            // Early when the engine is up, or a run began.
            while !matches!(now.recv_timeout(every), Err(RecvTimeoutError::Disconnected)) {
                let Some(inner) = weak.upgrade() else { return };
                Self(inner).look(&mut owner);
            }
        });
        let weak = Arc::downgrade(&sharing.0);
        sharing.0.parts.power.watch(Box::new(move || {
            if let Some(inner) = weak.upgrade() {
                Self(inner).power_changed();
            }
        }));
        sharing
    }

    fn state(&self) -> MutexGuard<'_, State> {
        self.0.state.locked()
    }

    /// Changes the state, keeps the Mac awake for exactly a job's life, and tells the interface.
    fn change<T>(&self, change: impl FnOnce(&mut State) -> T) -> T {
        let result = {
            let mut state = self.state();
            let result = change(&mut state);
            // With the lock held, so two changes can't apply theirs in the wrong order.
            if state.is_working() {
                self.0.parts.sleep.begin()
            } else {
                self.0.parts.sleep.end()
            }
            result
        };
        (self.0.parts.changed)();
        result
    }

    pub fn snapshot(&self) -> Snapshot {
        let state = self.state();
        Snapshot {
            status: match &state.engine {
                Engine::Off => Status::Off,
                Engine::Starting => Status::Starting,
                Engine::Error(message) => Status::Error(message.clone()),
                Engine::Running if state.job.as_ref().is_some_and(|job| job.trained) => Status::Trained,
                Engine::Running if state.job.as_ref().is_some_and(|job| job.helping) => Status::Helping,
                Engine::Running if state.job.is_some() => Status::Training,
                Engine::Running if self.paused_for_battery(&state) => Status::Paused,
                Engine::Running if self.charge(&state) < START_FROM_PERCENT => Status::LowBattery,
                Engine::Running if state.reach == Some(Reach::Offline) => Status::NoInternet,
                Engine::Running if state.endpoint_id.is_none() => Status::Starting, // nobody could find it yet
                Engine::Running if state.offered.is_none_or(|offer| !offer.available) => Status::WhileAway,
                Engine::Running => Status::Available,
            },
            on: matches!(state.engine, Engine::Starting | Engine::Running),
            lending: state.engine == Engine::Running && state.told.is_some(),
            job: state.job.clone(),
            loading: state.loading,
            offer: state.offered.unwrap_or(Offer { available: false, room_gb: 0.0 }),
            tends: state.tends,
            reach: state.reach,
            endpoint_id: state.endpoint_id.clone(),
            relay: state.relay.clone(),
            power: state.power,
            has_battery: self.0.parts.power.has_battery(),
            battery_percent: state.battery_percent,
            battery_low: self.charge(&state) < START_FROM_PERCENT,
            lid_notice: state.lid_notice,
            settings_pending: state.settings_pending,
            notice: state.notice.clone(),
        }
    }

    pub fn set_on(&self, on: bool) {
        let Parts { power, settings, .. } = &self.0.parts;
        if on && power.has_battery() && !settings.get().lid_notice_shown {
            self.change(|s| s.lid_notice = true);
        }
        self.enqueue(if on { Transition::Launch } else { Transition::Shutdown });
    }

    /// Turns it off for an update, unless a friend's job is there or on its way. Returns when it's
    /// off, or false.
    pub fn stop_if_idle(&self) -> bool {
        let (done, answer) = mpsc::channel();
        self.enqueue(Transition::ShutdownIfIdle(done));
        answer.recv().unwrap_or(false)
    }

    pub fn dismiss_lid_notice(&self) {
        self.0.parts.settings.update(|s| s.lid_notice_shown = true);
        self.change(|s| s.lid_notice = false);
    }

    /// Call after changing the limits: they reach the engine only as flags at start, so an idle
    /// engine restarts now, and a busy one once its job ends.
    pub fn apply_settings(&self) {
        let wanted = self.engine_args();
        let restart = self.change(|s| {
            // Off (the next start reads them), or nothing changed.
            let changed = s.launched_with.as_ref().is_some_and(|args| *args != wanted);
            s.settings_pending = changed && s.has_run();
            changed && !s.has_run()
        });
        if restart {
            self.enqueue(Transition::Restart);
        }
    }

    /// Ends the renter's session; they see an error. The engine keeps running. Returns when it's over.
    pub fn stop_job(&self) {
        let job = self.state().job.clone();
        if let Some(job) = job {
            self.end_session(&job.session_id, StopReason::StoppedByHost);
        }
    }

    /// Tells the engine who may use this Mac, if that changed. Until it's told, nobody may.
    pub fn tell_people(&self) {
        let people = (self.0.parts.connections.people)();
        let (generation, port, key) = {
            let state = self.state();
            let (Some(port), Some(key), Some(_)) = (state.port, state.key.clone(), state.offered) else { return };
            if state.told.as_ref() == Some(&people) {
                return;
            }
            (state.generation, port, key)
        };
        match self.0.parts.client.set_people(&people, &key, port) {
            Ok(()) => {
                let mut state = self.state();
                if state.generation == generation {
                    state.told = Some(people);
                }
            }
            Err(e) => {
                applog::note(&format!("couldn't tell the engine who may use this Mac: {e}"));
                let changed = self.0.parts.changed.clone();
                thread::spawn(move || {
                    thread::sleep(Duration::from_secs(1));
                    changed(); // which tries again
                });
            }
        }
    }

    fn enqueue(&self, transition: Transition) {
        let _ = self.0.transitions.send(transition);
    }

    fn perform(&self, transition: Transition) {
        let is_up = || self.state().pid.is_some();
        match transition {
            Transition::Launch => self.launch(),
            Transition::Shutdown => self.shutdown(),
            Transition::ShutdownIfIdle(done) => {
                let idle = !self.state().has_run();
                if idle {
                    self.shutdown();
                }
                let _ = done.send(idle);
            }
            Transition::Restart => {
                if is_up() {
                    self.shutdown();
                    self.launch();
                }
            }
            Transition::Cut => {
                if self.state().makes_way.is_some() && is_up() {
                    self.end_engine(Some(Duration::ZERO));
                    self.launch();
                }
            }
        }
    }

    // Its owner

    /// Is somebody at this Mac, and how much of it is free? Whoever's run is on it hears that first.
    fn look(&self, owner: &mut Owner) {
        let mac = &*self.0.parts.spare;
        let (generation, port, key, before, held) = {
            let state = self.state();
            let (Engine::Running, Some(port), Some(key)) = (&state.engine, state.port, state.key.clone()) else {
                *owner = Owner::default();
                return;
            };
            let held = state.job.as_ref().map_or(0.0, |job| job.memory_gb);
            (state.generation, port, key, state.offered, held)
        };
        let here = owner.is_here(mac, Instant::now());
        let room_gb = spare::room_gb(mac.free_gb() + held, self.memory_cap_gb(), before.map(|offer| offer.room_gb));
        let offer = Offer { available: !here, room_gb };
        if before != Some(offer) {
            if let Err(e) = self.0.parts.client.set_offer(offer, &key, port) {
                return applog::note(&format!("couldn't tell the engine what others can have: {e}")); // the next look does
            }
            self.change(|s| {
                if s.generation == generation {
                    s.offered = Some(offer);
                }
            });
        }
        self.remember(offer);
        let too_long = {
            let mut state = self.state();
            let theirs = state.job.as_ref().is_some_and(|job| job.owner.is_some()) || state.loading_theirs;
            if state.generation != generation || offer.available || !theirs {
                state.makes_way = None;
                false
            } else {
                state.makes_way.get_or_insert_with(Instant::now).elapsed() >= MAKES_WAY_WITHIN
            }
        };
        if too_long {
            applog::note("the engine still had somebody's run when its owner was back, so it's started again");
            self.enqueue(Transition::Cut);
        }
    }

    /// For the next weeks: when it's free, and when it works for others.
    fn remember(&self, offer: Offer) {
        let habits = &self.0.parts.habits;
        let snapshot = self.snapshot();
        let helps = snapshot.job.is_some_and(|job| job.owner.is_some());
        let paused = matches!(snapshot.status, Status::Paused | Status::LowBattery | Status::NoInternet);
        habits.saw(offer.available && !paused, helps, now());
        let tends = habits.tends(now());
        if tends != snapshot.tends {
            self.change(|s| s.tends = tends);
        }
    }

    // Power

    fn paused_for_battery(&self, state: &State) -> bool {
        state.power == PowerState::Battery && self.0.parts.settings.get().only_on_power
    }

    /// The charge that matters while taking jobs on battery; 100 on power, or on a Mac without one.
    fn charge(&self, state: &State) -> u32 {
        let on_battery = state.power == PowerState::Battery && !self.0.parts.settings.get().only_on_power;
        state.battery_percent.filter(|_| on_battery).unwrap_or(100)
    }

    fn power_changed(&self) {
        let power = &self.0.parts.power;
        // Unplugged, or down to 30%, mid-job: the engine finishes the current step, then the
        // session ends. Once while it lasts, however many notifications follow; plugging in and
        // out again sends it again (in case the first one failed).
        let stop = self.change(|s| {
            s.power = power.state();
            s.battery_percent = power.battery_percent();
            let session = s.job.as_ref()?.session_id.clone();
            let reason = if self.paused_for_battery(s) {
                StopReason::OnBattery
            } else if self.charge(s) <= STOP_AT_PERCENT {
                StopReason::LowBattery
            } else {
                s.battery_stop_sent = None;
                return None;
            };
            if s.battery_stop_sent.as_ref() == Some(&session) {
                return None;
            }
            s.battery_stop_sent = Some(session.clone());
            Some((session, reason))
        });
        if let Some((session, reason)) = stop {
            let sharing = self.clone();
            thread::spawn(move || sharing.end_session(&session, reason));
        }
    }

    /// This Mac as the user's own runs reach it, and whether nothing is on it. None: it isn't lent, so its engine
    /// isn't running.
    pub fn for_own_runs(&self) -> Option<(HostConnection, bool)> {
        let free = matches!(self.snapshot().status, Status::Available | Status::WhileAway);
        let state = self.state();
        let way =
            HostConnection { endpoint_id: state.endpoint_id.clone()?, port: state.port?, key: state.key.clone()? };
        Some((way, free))
    }

    // The engine

    /// The memory a job may use, in GB.
    pub fn memory_cap_gb(&self) -> f64 {
        let percent = f64::from(self.0.parts.settings.get().memory_cap_percent());
        (self.0.parts.memory_gb * percent / 100.0 * 10.0).round() / 10.0
    }

    fn engine_args(&self) -> Vec<String> {
        let mut args = args!["--port", PORT, "--max-model-gb", format!("{:.1}", self.memory_cap_gb())];
        if self.0.parts.settings.get().only_on_power {
            args.push("--only-on-power".into());
        }
        args
    }

    fn launch(&self) {
        if self.state().pid.is_some() {
            return;
        }
        let helpers = &self.0.parts.helpers;
        let generation = self.change(|s| {
            s.generation += 1;
            s.forget_engine(Engine::Starting);
            s.notice = None;
            s.settings_pending = false;
            s.generation
        });
        let secret = |account| load_or_create(&*self.0.parts.keys, account).map_err(|e| e.to_string());
        let file = |secret: &str| keyfile::write(secret, &helpers.run_dir).map_err(|e| e.to_string());
        let prepared = (|| {
            let (key, identity) = (secret(KEY_ACCOUNT)?, secret(IDENTITY_ACCOUNT)?);
            Ok::<_, String>((file(&key)?, file(&identity)?, key))
        })();
        let (key_file, identity_file, key) = match prepared {
            Ok(files) => files,
            Err(e) => {
                let why = format!("Couldn't prepare the host key: {e}");
                return self.change(|s| s.engine = Engine::Error(why));
            }
        };
        let limits = self.engine_args();
        let mut args = args!["--key-file", key_file.display(), "--identity-file", identity_file.display()];
        args.push("--connections".into());
        args.extend(limits.clone());
        let mut command = (helpers.command)("postlab.engine", args);
        command.delete_after_exit.extend([key_file, identity_file]);
        let mut child = match helpers.runner.start(command) {
            Ok(child) => child,
            Err(e) => return self.engine_ended(generation, Err(e)),
        };
        self.change(|s| {
            s.pid = Some(child.pid);
            s.key = Some(key);
            s.launched_with = Some(limits);
        });
        let sharing = self.clone();
        thread::spawn(move || {
            for event in child.by_ref().filter_map(|line| EngineEvent::parse(&line)) {
                sharing.apply(generation, event);
            }
            sharing.engine_ended(generation, child.finish());
        });
    }

    /// Ends any session, then stops the engine and waits for it to exit (it holds the port).
    fn shutdown(&self) {
        let job = self.state().job.clone();
        if let Some(job) = job {
            self.end_session(&job.session_id, StopReason::StoppedByHost);
        }
        self.end_engine(None);
    }

    /// `grace`: how long it may take to end by itself (default: the runner's).
    fn end_engine(&self, grace: Option<Duration>) {
        let runner = &self.0.parts.helpers.runner;
        let pid = {
            let mut state = self.state();
            state.generation += 1; // what it still says no longer counts
            state.pid
        };
        if let Some(pid) = pid {
            runner.stop(pid, grace);
            let deadline = Instant::now() + Duration::from_secs(10);
            while runner.pids().contains(&pid) && Instant::now() < deadline {
                thread::sleep(Duration::from_millis(10));
            }
        }
        self.change(|s| s.forget_engine(Engine::Off));
    }

    fn end_session(&self, session: &str, reason: StopReason) {
        let (port, key) = {
            let state = self.state();
            (state.port, state.key.clone())
        };
        let (Some(port), Some(key)) = (port, key) else { return };
        if let Err(e) = self.0.parts.client.delete_session(session, &key, port, reason) {
            self.change(|s| s.notice = Some(format!("Couldn't stop the job: {e}")));
        }
    }

    fn engine_ended(&self, generation: u64, result: Result<(), ProcessFailure>) {
        let why = match result {
            Ok(()) => "The engine stopped unexpectedly.".into(),
            Err(e @ ProcessFailure::LaunchFailed(_)) => format!("The engine couldn't start: {}", e.reason()),
            // The full stderr is in the engine's log file; its last line says what went wrong.
            Err(ProcessFailure::Exited { code, ref stderr_tail }) if stderr_tail.trim().is_empty() => {
                format!("The engine stopped (exit code {code}).")
            }
            Err(ref e @ ProcessFailure::Exited { code, .. }) => {
                let last: String = e.reason().chars().take(200).collect();
                format!("The engine stopped (exit code {code}): {last}")
            }
        };
        self.change(|s| {
            if s.generation == generation {
                s.forget_engine(Engine::Error(why));
            }
        });
    }

    fn apply(&self, generation: u64, event: EngineEvent) {
        let started = matches!(event, EngineEvent::SessionStarted { .. });
        let ready = matches!(event, EngineEvent::Ready { .. });
        if !matches!(event, EngineEvent::Network { .. } | EngineEvent::Ready { .. }) {
            self.state().loading_theirs = matches!(event, EngineEvent::SessionLoading { owner: Some(_), .. });
        }
        let restart = self.change(|s| {
            if s.generation != generation {
                return false;
            }
            match event {
                EngineEvent::Ready { port } => {
                    s.port = Some(port);
                    s.engine = Engine::Running;
                    self.set_online(s, false); // until the engine says otherwise
                }
                EngineEvent::Network { endpoint_id, online, relay } => {
                    s.endpoint_id = Some(endpoint_id);
                    s.relay = relay;
                    self.set_online(s, online);
                }
                EngineEvent::SessionLoading { helping, .. } => s.loading = !helping,
                EngineEvent::SessionLoadFailed {} => {
                    s.loading = false;
                    return std::mem::take(&mut s.settings_pending);
                }
                EngineEvent::SessionStarted { session, base_model, owner, helping } => {
                    s.loading = false;
                    s.job = Some(FriendsJob { owner, helping, ..FriendsJob::new(&session, &base_model) });
                    s.notice = None;
                }
                EngineEvent::TrainStep { session, step, tokens, loss, memory_gb } => {
                    let same = s.job.take().filter(|job| job.session_id == session);
                    let job = same.unwrap_or_else(|| FriendsJob::new(&session, ""));
                    s.job =
                        Some(FriendsJob { step, tokens, loss, memory_gb, last_activity: now(), trained: false, ..job });
                }
                EngineEvent::CheckpointSaved { session, last } => {
                    if let Some(job) = s.job.as_mut().filter(|job| job.session_id == session) {
                        job.trained = last;
                    }
                }
                EngineEvent::SessionEnded { session } => {
                    if s.job.as_ref().is_some_and(|job| job.session_id == session) {
                        s.job = None;
                        s.notice = None; // a "Couldn't stop the job" is moot once it's gone
                        return std::mem::take(&mut s.settings_pending);
                    }
                }
            }
            false
        });
        if restart {
            self.enqueue(Transition::Restart);
        }
        if started || ready {
            let _ = self.0.look_now.send(());
        }
        if started {
            self.power_changed(); // unplugged while the model was loading: there was no job to pause yet
        }
    }

    fn set_online(&self, state: &mut State, online: bool) {
        if online {
            state.reach_timer += 1;
            state.reach = Some(Reach::Reachable);
            return;
        }
        if matches!(state.reach, Some(Reach::Offline | Reach::Connecting)) {
            return; // the timer is already running, or has run out
        }
        state.reach = Some(Reach::Connecting);
        state.reach_timer += 1;
        let (weak, timer) = (Arc::downgrade(&self.0), state.reach_timer);
        let wait = self.0.parts.offline_after;
        thread::spawn(move || {
            thread::sleep(wait);
            let Some(inner) = weak.upgrade() else { return };
            Self(inner).change(|s| {
                if s.reach_timer == timer {
                    s.reach = Some(Reach::Offline);
                }
            });
        });
    }
}
