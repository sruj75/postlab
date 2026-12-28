//! Runs `postlab.gateway` while PostLab is open (SPEC-gateway): scripts talk to it as if it were
//! Tinker. It asks here for a Mac, and says how each run goes. Keys only pass through its private
//! stdin.

use std::sync::{Arc, Mutex};
use std::thread;
use std::time::Duration;

use serde::Deserialize;
use serde_json::{Value, json};

use crate::args;
use crate::events::ProgressEvent;
use crate::helpers::{Changed, Helpers};
use crate::hosts::HostConnection;
use crate::keyfile;
use crate::paths::AppPaths;
use crate::process::{Command, ProcessInput};
use crate::secrets::{SecretError, Secrets};
use crate::sync::LockExt;

/// Written into people's scripts and shell settings, so it never changes by itself.
pub const PORT: u16 = 8791;
const KEY_ACCOUNT: &str = "script-key";

/// A run needs a Mac.
#[derive(Clone, Debug, PartialEq, Deserialize)]
pub struct NeedMac {
    ask: u32,
    /// The run's, and its folder's.
    pub id: String,
    pub base_model: String,
    /// Only this Mac will do: it has the saved state.
    pub only: Option<String>,
    /// What the last Mac answered, as an error code.
    pub refused: Option<String>,
}

pub struct Found {
    pub host: HostConnection,
    pub name: String,
}

pub struct NotFound {
    /// What the script is told.
    pub why: String,
    pub room_gb: f64,
}

/// What the gateway needs of the rest of PostLab.
pub trait Desk: Send + Sync {
    /// Takes as long as it takes.
    fn find_mac(&self, need: &NeedMac) -> Result<Found, NotFound>;
    /// The biggest model that a Mac online now takes. 0 if there's none.
    fn room_gb(&self) -> f64;
    /// A run started, or has a Mac now: its `job.json` changed.
    fn run(&self, id: &str);
    fn progress(&self, id: &str, event: ProgressEvent);
    /// The gateway stopped, and its runs with it.
    fn gone(&self);
}

#[derive(Clone)]
pub struct Gateway(Arc<Inner>);

struct Inner {
    helpers: Helpers,
    keys: Arc<dyn Secrets>,
    args: Vec<String>,
    retry_after: Duration,
    changed: Changed,
    state: Mutex<State>,
}

#[derive(Default)]
struct State {
    started: bool,
    ready: bool,
    problem: Option<String>,
    input: Option<ProcessInput>,
}

#[derive(Deserialize)]
#[serde(tag = "event", rename_all = "snake_case")]
enum Line {
    Ready {},
    NeedMac(NeedMac),
    Room { ask: u32 },
    Run { id: String },
    Progress { id: String, progress: Value },
}

impl Gateway {
    pub fn new(helpers: Helpers, keys: Arc<dyn Secrets>, paths: &AppPaths, changed: Changed) -> Self {
        Self::with_retry(helpers, keys, paths, changed, Duration::from_millis(500))
    }

    pub fn with_retry(
        helpers: Helpers,
        keys: Arc<dyn Secrets>,
        paths: &AppPaths,
        changed: Changed,
        retry_after: Duration,
    ) -> Self {
        let args = args!["--jobs", paths.rent_jobs().display(), "--port", PORT];
        Self(Arc::new(Inner { helpers, keys, args, retry_after, changed, state: Mutex::default() }))
    }

    /// Once, when Python is there. It's started again whenever it stops, until PostLab quits.
    pub fn start(&self, desk: Arc<dyn Desk>) {
        if !std::mem::replace(&mut self.0.state.locked().started, true) {
            let gateway = self.clone();
            thread::spawn(move || gateway.keep_running(&desk));
        }
    }

    pub fn is_ready(&self) -> bool {
        self.0.state.locked().ready
    }

    /// Why scripts can't reach PostLab.
    pub fn problem(&self) -> Option<String> {
        self.0.state.locked().problem.clone()
    }

    /// Made the first time it's needed.
    pub fn key(&self) -> Result<String, SecretError> {
        let kept = self.0.keys.get(KEY_ACCOUNT)?.filter(|key| !key.is_empty());
        kept.map_or_else(|| self.make_key(), Ok)
    }

    fn make_key(&self) -> Result<String, SecretError> {
        let key = format!("tml-postlab-{}", keyfile::generate()); // the SDK wants the "tml-"
        self.0.keys.set(KEY_ACCOUNT, &key)?;
        Ok(key)
    }

    /// The old one stops working at once.
    pub fn new_key(&self) -> Result<(), SecretError> {
        let key = self.make_key()?;
        self.send(&json!({"cmd": "key", "key": key}));
        Ok(())
    }

    /// The run ends, its script gets an error saying so, and its Mac is free.
    pub fn stop_run(&self, id: &str) {
        self.send(&json!({"cmd": "stop", "id": id}));
    }

    fn send(&self, command: &Value) {
        let input = self.0.state.locked().input.clone();
        if let Some(input) = input {
            input.send(&command.to_string());
        }
    }

    fn keep_running(&self, desk: &Arc<dyn Desk>) {
        let Inner { helpers, retry_after, changed, state, .. } = &*self.0;
        let mut failures = 0;
        while !helpers.runner.is_closed() {
            let why = self.run_once(desk, &mut failures).unwrap_or_else(|| "it stopped".into());
            {
                let mut state = state.locked();
                (state.ready, state.input) = (false, None);
                failures += 1;
                // A taken port is worth saying at once. Anything else may be bad luck the first time.
                if why.starts_with("Port ") {
                    state.problem = Some(why);
                } else if failures > 1 {
                    let why: String = why.chars().take(200).collect();
                    state.problem = Some(format!("The part that scripts talk to keeps stopping: {why}"));
                }
            }
            desk.gone();
            changed();
            thread::sleep(*retry_after * (1 << (failures - 1).min(6)));
        }
    }

    /// Until it ends. Returns why, if it says so.
    fn run_once(&self, desk: &Arc<dyn Desk>, failures: &mut u32) -> Option<String> {
        let Inner { helpers, args, changed, state, .. } = &*self.0;
        let key = match self.key() {
            Ok(key) => key,
            Err(e) => return Some(format!("the Keychain didn't give its key ({e})")),
        };
        let command = Command { with_input: true, ..(helpers.command)("postlab.gateway", args.clone()) };
        let mut child = match helpers.runner.start(command) {
            Ok(child) => child,
            Err(e) => return Some(e.reason()),
        };
        state.locked().input = Some(child.input.clone());
        self.send(&json!({"cmd": "key", "key": key}));
        for line in &mut child {
            match serde_json::from_str(&line) {
                Ok(Line::Ready {}) => {
                    *failures = 0;
                    {
                        let mut state = state.locked();
                        (state.ready, state.problem) = (true, None);
                    }
                    changed();
                }
                Ok(Line::NeedMac(need)) => {
                    // On its own thread: asking the Macs takes a while, and Stop must get through.
                    let (gateway, desk) = (self.clone(), desk.clone());
                    thread::spawn(move || gateway.send(&answer(&need, desk.find_mac(&need))));
                }
                Ok(Line::Room { ask }) => {
                    let (gateway, desk) = (self.clone(), desk.clone());
                    thread::spawn(move || {
                        gateway.send(&json!({"cmd": "room", "ask": ask, "room_gb": desk.room_gb()}));
                    });
                }
                Ok(Line::Run { id }) => desk.run(&id),
                Ok(Line::Progress { id, progress }) => {
                    if let Ok(event) = serde_json::from_value(progress) {
                        desk.progress(&id, event);
                    }
                }
                Err(_) => {}
            }
        }
        child.finish().err().map(|e| e.reason())
    }
}

fn answer(need: &NeedMac, found: Result<Found, NotFound>) -> Value {
    match found {
        Ok(Found { host, name }) => json!({
            "cmd": "use", "ask": need.ask, "url": host.base_url(), "key": host.key, "id": host.endpoint_id, "name": name,
        }),
        Err(NotFound { why, room_gb }) => json!({"cmd": "none", "ask": need.ask, "why": why, "room_gb": room_gb}),
    }
}
