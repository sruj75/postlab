//! Runs `postlab.link` as long as PostLab runs (SPEC-connections: From Mac to Mac). It keeps a
//! connection to every Mac we know, and gives each host a localhost port, which jobs, Try it and
//! Finish go through. If it dies it's started again and told everything again, with the same ports:
//! a running job only sees a dropped connection, which it retries.

use std::collections::{BTreeMap, BTreeSet, HashMap};
use std::sync::{Arc, Mutex, OnceLock};
use std::thread;
use std::time::{Duration, Instant};

use serde::Deserialize;
use serde_json::{Map, Value, json};

use crate::args;
use crate::connections::Taken;
use crate::helpers::{Changed, Helpers};
use crate::hosts::{HostInfo, HostLinks, HostPath, PathKind};
use crate::identity::Id;
use crate::keyfile;
use crate::mail::{Carrier, Post};
use crate::process::{Command, ProcessFailure, ProcessInput};
use crate::secrets::{Secrets, load_or_create};
use crate::sync::LockExt;

/// What hosts know this Mac by, so it's the same at every start.
pub const IDENTITY_ACCOUNT: &str = "link-identity";
/// One that ran this long didn't stop because of how it was started.
const RAN_WELL: Duration = Duration::from_secs(60);
/// A Mac that's about to sleep waits this long for the goodbyes.
const GOODBYE_WITHIN: Duration = Duration::from_secs(1);
/// Whoever is there is heard from by then, also through a relay.
const HEARD_WITHIN: Duration = Duration::from_secs(5);

#[derive(Clone)]
pub struct Links(Arc<Inner>);

struct Inner {
    helpers: Helpers,
    keys: Arc<dyn Secrets>,
    retry_after: Duration,
    changed: Changed,
    /// Takes what's for `mail`.
    post: OnceLock<Box<dyn Fn(Post) + Send + Sync>>,
    state: Mutex<State>,
}

#[derive(Default)]
struct State {
    /// Everybody's Macs, and what each is told about this one.
    known: BTreeMap<Id, Option<HostInfo>>,
    /// Those of them that are there.
    peers: HashMap<Id, HostPath>,
    /// What those say about themselves.
    states: HashMap<Id, HostInfo>,
    listening: Option<Instant>,
    asleep: bool,
    /// The helper has said goodbye to everybody.
    quiet: bool,
    wanted: BTreeSet<String>,
    ports: HashMap<String, u16>,
    problem: Option<String>,
    running: bool,
    /// Bumped on every stop, so a helper we've let go of can't touch the new one's links.
    generation: u64,
    helper: Option<(u32, ProcessInput)>,
    /// Helpers in a row that didn't last.
    failures: u32,
}

impl State {
    /// All that a new helper has to know.
    fn tell_everything(&self) {
        if self.asleep {
            self.sleep();
        }
        self.tell_known();
        self.known.iter().filter(|(_, state)| state.is_some()).for_each(|(mac, state)| self.say(mac, state));
        self.wanted.iter().for_each(|id| self.open(id));
    }

    fn tell_known(&self) {
        // Without addresses: iroh finds them.
        let macs: Map<String, Value> = self.known.keys().map(|id| (id.to_string(), json!([]))).collect();
        self.send(&json!({"cmd": "peers", "macs": macs}));
    }

    fn say(&self, mac: &Id, state: &Option<HostInfo>) {
        self.send(&json!({"cmd": "say", "id": mac, "state": state}));
    }

    fn sleep(&self) {
        self.send(&json!({"cmd": "sleep"}));
    }

    fn open(&self, id: &str) {
        self.send(&json!({"cmd": "open", "id": id, "port": self.ports.get(id).copied().unwrap_or(0)}));
    }

    fn close(&self, id: &str) {
        self.send(&json!({"cmd": "close", "id": id}));
    }

    fn send(&self, command: &Value) {
        if let Some((_, input)) = &self.helper {
            input.send(&command.to_string());
        }
    }

    /// What the helper said. True when something changed.
    fn take(&mut self, line: Line) -> bool {
        match line.event.as_str() {
            "listening" => (self.problem, self.listening) = (None, Some(Instant::now())),
            "asleep" => self.quiet = true,
            "peer" | "state" => {
                let Some(mac) = line.id.parse().ok().filter(|mac| self.known.contains_key(mac)) else { return false };
                if line.event == "state" {
                    match line.state.and_then(HostInfo::from_afar) {
                        Some(info) => self.states.insert(mac, info),
                        None => self.states.remove(&mac),
                    };
                } else if let Some(path) = line.path() {
                    self.peers.insert(mac, path);
                } else {
                    self.peers.remove(&mac);
                    self.states.remove(&mac);
                }
            }
            _ if !self.wanted.contains(&line.id) => return false,
            "link_open" => {
                if let Some(port) = line.port {
                    self.ports.insert(line.id, port);
                }
                self.problem = None;
            }
            // Another app took the port while the helper was down: any other one will do.
            "link_error" if self.ports.remove(&line.id).is_some() => self.open(&line.id),
            "link_error" => {
                let why = line.message.unwrap_or_else(|| "no details".into());
                self.problem = Some(format!("Couldn't make a connection to this host: {why}"));
            }
            _ => return false,
        }
        true
    }
}

#[derive(Deserialize)]
struct Line {
    event: String,
    #[serde(default)]
    id: String,
    there: Option<bool>,
    state: Option<Value>,
    port: Option<u16>,
    /// "direct" or "relay". None: not known.
    kind: Option<String>,
    rtt_ms: Option<f64>,
    message: Option<String>,
    n: Option<u64>,
    sealed: Option<String>,
    how: Option<Taken>,
}

impl Line {
    /// What it says that's for `mail`, if it does.
    fn post(&self) -> Option<Post> {
        let from = self.id.parse();
        Some(match self.event.as_str() {
            "listening" => Post::Fresh,
            "peer" if self.there == Some(true) => Post::There(from.ok()?),
            "peer" => Post::Gone(from.ok()?),
            "message" => Post::Message { from: from.ok()?, n: self.n?, sealed: self.sealed.clone()? },
            "stranger" => Post::Stranger { n: self.n?, sealed: self.sealed.clone()? },
            "took" => Post::Took { from: from.ok()?, n: self.n?, how: self.how? },
            _ => return None,
        })
    }

    fn path(&self) -> Option<HostPath> {
        let kind = self.kind.as_deref().and_then(PathKind::named);
        (self.there == Some(true)).then_some(HostPath { kind, rtt_ms: self.rtt_ms })
    }
}

impl Links {
    pub fn new(helpers: Helpers, keys: Arc<dyn Secrets>, changed: Changed) -> Self {
        Self::with_retry(helpers, keys, changed, Duration::from_millis(500))
    }

    pub fn with_retry(helpers: Helpers, keys: Arc<dyn Secrets>, changed: Changed, retry_after: Duration) -> Self {
        Self(Arc::new(Inner { helpers, keys, retry_after, changed, post: OnceLock::new(), state: Mutex::default() }))
    }

    /// Before `start`: who gets the letters. It's called in order, and must not wait.
    pub fn on_post(&self, take: impl Fn(Post) + Send + Sync + 'static) {
        let _ = self.0.post.set(Box::new(take));
    }

    /// From now on, until `stop`. Called once PostLab's Python is installed.
    pub fn start(&self) {
        let mut state = self.0.state.locked();
        if !std::mem::replace(&mut state.running, true) {
            let (links, generation) = (self.clone(), state.generation);
            thread::spawn(move || links.run(generation));
        }
    }

    /// Before quitting. Returns when the helper has said goodbye to everybody, or after 2 seconds.
    pub fn stop(&self) {
        let runner = &self.0.helpers.runner;
        let helper = {
            let mut state = self.0.state.locked();
            let (known, wanted) = (std::mem::take(&mut state.known), std::mem::take(&mut state.wanted));
            let (generation, helper) = (state.generation + 1, state.helper.take());
            *state = State { known, wanted, generation, asleep: state.asleep, ..State::default() };
            helper
        };
        let Some((pid, input)) = helper else { return };
        input.close();
        let deadline = Instant::now() + Duration::from_secs(2);
        while runner.pids().contains(&pid) && Instant::now() < deadline {
            thread::sleep(Duration::from_millis(10));
        }
        runner.stop(pid, None);
    }

    /// Before this Mac sleeps. Returns when everybody has heard, or after a second.
    pub fn sleep(&self) {
        let told = {
            let mut state = self.0.state.locked();
            (state.asleep, state.quiet) = (true, false);
            state.sleep();
            state.helper.is_some()
        };
        let deadline = Instant::now() + GOODBYE_WITHIN;
        while told && !self.0.state.locked().quiet && Instant::now() < deadline {
            thread::sleep(Duration::from_millis(5));
        }
    }

    /// It's awake again: everybody is contacted anew.
    pub fn wake(&self) {
        let mut state = self.0.state.locked();
        state.asleep = false;
        state.listening = state.listening.map(|_| Instant::now());
        state.send(&json!({"cmd": "wake"}));
    }

    /// Everybody's Macs, and what each is told about this one: None if it isn't shared. Whoever isn't
    /// on it any more is cut off.
    pub fn know(&self, macs: BTreeMap<Id, Option<HostInfo>>) {
        let mut state = self.0.state.locked();
        let before = std::mem::replace(&mut state.known, macs);
        if !before.keys().eq(state.known.keys()) {
            let State { peers, states, known, .. } = &mut *state;
            peers.retain(|id, _| known.contains_key(id));
            states.retain(|id, _| known.contains_key(id));
            state.tell_known();
        }
        for (mac, new) in &state.known {
            if before.get(mac).unwrap_or(&None) != new {
                state.say(mac, new);
            }
        }
    }

    /// It has only just begun to listen, so somebody who seems offline may be there.
    pub fn is_new(&self) -> bool {
        let state = self.0.state.locked();
        let heard = state.listening.is_some_and(|since| since.elapsed() > HEARD_WITHIN)
            || state.known.keys().all(|id| state.peers.contains_key(id));
        state.running && !state.asleep && state.problem.is_none() && !heard
    }

    /// Why nobody can be reached, when that's up to this Mac.
    pub fn problem(&self) -> Option<String> {
        self.0.state.locked().problem.clone()
    }

    fn command(&self) -> Result<Command, ProcessFailure> {
        let Inner { helpers, keys, .. } = &*self.0;
        let failed = |why: String| ProcessFailure::LaunchFailed(format!("this Mac's ID isn't available: {why}"));
        let identity = load_or_create(&**keys, IDENTITY_ACCOUNT).map_err(|e| failed(e.to_string()))?;
        let file = keyfile::write(&identity, &helpers.run_dir).map_err(|e| failed(e.to_string()))?;
        let mut command = (helpers.command)("postlab.link", args!["--identity-file", file.display()]);
        command.with_input = true;
        command.delete_after_exit.push(file);
        Ok(command)
    }

    /// One helper after another, until `generation` is over.
    fn run(&self, generation: u64) {
        let Inner { helpers, retry_after, changed, state, .. } = &*self.0;
        loop {
            let (command, began) = (self.command(), Instant::now());
            let started = {
                let mut state = state.locked();
                if state.generation != generation {
                    return;
                }
                let started = command.and_then(|command| helpers.runner.start(command));
                if let Ok(child) = &started {
                    state.helper = Some((child.pid, child.input.clone()));
                    state.tell_everything();
                }
                started
            };
            let ended = started.and_then(|mut child| {
                for line in &mut child {
                    if self.receive(generation, &line) {
                        changed();
                    }
                }
                child.finish()
            });
            let failures = {
                let mut state = state.locked();
                if state.generation != generation {
                    return;
                }
                state.helper = None;
                state.peers.clear();
                state.states.clear();
                state.listening = None;
                state.failures = if began.elapsed() < RAN_WELL { state.failures + 1 } else { 1 };
                // Once can be bad luck; more often is worth saying.
                if state.failures > 1 {
                    let why = ended.err().map_or_else(|| "it stopped".into(), |e| e.reason());
                    let why: String = why.chars().take(200).collect();
                    state.problem = Some(format!("PostLab's connection helper keeps stopping: {why}"));
                }
                state.failures
            };
            changed();
            thread::sleep(*retry_after * (1 << (failures - 1).min(6)));
        }
    }

    /// True when something changed.
    fn receive(&self, generation: u64, line: &str) -> bool {
        let Ok(line) = serde_json::from_str::<Line>(line) else { return false };
        let post = line.post();
        let mut state = self.0.state.locked();
        if state.generation != generation {
            return false;
        }
        let changed = state.take(line);
        drop(state);
        if let (Some(post), Some(take)) = (post, self.0.post.get()) {
            take(post); // after the change, so `is_there` knows
        }
        changed
    }
}
impl Carrier for Links {
    fn is_there(&self, mac: &Id) -> bool {
        self.0.state.locked().peers.contains_key(mac)
    }

    fn send(&self, mac: &Id, n: u64, sealed: &str) {
        self.0.state.locked().send(&json!({"cmd": "send", "id": mac, "n": n, "sealed": sealed}));
    }

    fn ask(&self, mac: &Id, n: u64, sealed: &str, slowly: bool) {
        let ask = json!({"cmd": "ask", "id": mac, "n": n, "sealed": sealed, "slowly": slowly});
        self.0.state.locked().send(&ask);
    }

    fn stop_asking(&self, n: u64) {
        self.0.state.locked().send(&json!({"cmd": "stop", "n": n}));
    }

    fn took(&self, mac: &Id, n: u64, how: Taken) {
        self.0.state.locked().send(&json!({"cmd": "took", "id": mac, "n": n, "how": how}));
    }

    fn answer(&self, n: u64, how: Taken) {
        self.0.state.locked().send(&json!({"cmd": "answer", "n": n, "how": how}));
    }
}

impl HostLinks for Links {
    fn keep(&self, endpoint_ids: BTreeSet<String>) {
        let mut state = self.0.state.locked();
        let before = std::mem::replace(&mut state.wanted, endpoint_ids);
        for id in before.difference(&state.wanted.clone()) {
            state.ports.remove(id);
            state.close(id);
        }
        state.wanted.difference(&before).for_each(|id| state.open(id));
    }

    fn port(&self, endpoint_id: &str) -> Option<u16> {
        self.0.state.locked().ports.get(endpoint_id).copied()
    }

    fn path(&self, mac: &Id) -> Option<HostPath> {
        self.0.state.locked().peers.get(mac).copied()
    }

    fn state(&self, mac: &Id) -> Option<HostInfo> {
        self.0.state.locked().states.get(mac).cloned()
    }
}
