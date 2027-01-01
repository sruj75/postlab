//! Runs `postlab.gateway` while PostLab is open (SPEC-gateway): scripts talk to it as if it were
//! Tinker. It asks here for a Mac, and says how each run goes. The Macs' keys only pass through its
//! private stdin. The key that scripts show it is in a file that only this user can read, where
//! `postlab` finds it.

use std::fs;
use std::io::{self, Write};
use std::path::PathBuf;
use std::sync::{Arc, Mutex};
use std::thread;
use std::time::Duration;

use serde::{Deserialize, Serialize};
use serde_json::{Value, json};

use crate::args;
use crate::events::ProgressEvent;
use crate::helpers::{Changed, Helpers};
use crate::hosts::HostConnection;
use crate::keyfile;
use crate::paths::AppPaths;
use crate::platform;
use crate::process::{Command, ProcessInput};
use crate::sync::LockExt;

/// Written into people's scripts and shell settings, so it never changes by itself.
pub const PORT: u16 = 8791;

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
    /// The Macs that other runs of this user have, and those that this run was sent away from.
    #[serde(default)]
    pub taken: Vec<String>,
    #[serde(default)]
    pub not_on: Vec<String>,
    /// About how many it still has to train on.
    pub tokens: Option<f64>,
}

/// A run has many answers to write, and other Macs could write some of them.
#[derive(Clone, Debug, PartialEq, Deserialize)]
pub struct NeedHelper {
    ask: u32,
    /// The run's.
    pub id: String,
    pub base_model: String,
    /// The Macs that this user's runs have, and those that couldn't help lately.
    pub not_on: Vec<String>,
    /// It may have room for some layers of the model only.
    #[serde(default)]
    pub part: bool,
    /// As in `NeedMac`.
    pub tokens: Option<f64>,
}

pub struct Found {
    pub host: HostConnection,
    pub name: String,
    pub facts: Facts,
}

/// What a planner has to know of a Mac, as far as it's known (SPEC-planner).
#[derive(Clone, Debug, Default, PartialEq, Serialize)]
pub struct Facts {
    /// For a model, now.
    pub room_gb: Option<f64>,
    /// Tokens a second with this model, in this user's runs before.
    pub speed: Option<f64>,
    /// Bytes a second to other Macs, the same.
    pub link: Option<f64>,
    /// Seconds until all of the model is there.
    pub join_s: Option<f64>,
    /// The chance that it's still available in an hour.
    pub stays: Option<f64>,
    /// Hours that it worked for others in the last 7 days.
    pub helped: Option<f64>,
}

pub struct NotFound {
    /// What the script is told.
    pub why: String,
    pub room_gb: f64,
    /// One may get free: the run asks again in a moment.
    pub wait: bool,
    /// The model is too big for each of them, but they could share its layers out.
    pub together: Vec<CouldShare>,
    /// This Mac, if it could hold some too, and whether the user said that it may.
    pub own: Option<(CouldShare, bool)>,
}

/// A Mac that could hold some layers of a model.
pub struct CouldShare {
    pub mac: Found,
    /// Not busy with something else.
    pub free: bool,
}

/// What the gateway needs of the rest of PostLab.
pub trait Desk: Send + Sync {
    /// Takes as long as it takes.
    fn find_mac(&self, need: &NeedMac) -> Result<Found, NotFound>;
    /// At once. None: no other Mac is idle.
    fn find_helper(&self, need: &NeedHelper) -> Option<Found>;
    /// The biggest model that a Mac online now takes. 0 if there's none.
    fn rooms_gb(&self) -> Vec<f64>;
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
    /// Its address and key, for scripts.
    file: PathBuf,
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
    /// The command that says which Macs there are.
    macs: Option<Value>,
}

#[derive(Deserialize)]
#[serde(tag = "event", rename_all = "snake_case")]
enum Line {
    Ready {},
    NeedMac(NeedMac),
    NeedHelper(NeedHelper),
    Room { ask: u32 },
    Run { id: String },
    Progress { id: String, progress: Value },
}

impl Gateway {
    pub fn new(helpers: Helpers, paths: &AppPaths, changed: Changed) -> Self {
        Self::with_retry(helpers, paths, changed, Duration::from_millis(500))
    }

    pub fn with_retry(helpers: Helpers, paths: &AppPaths, changed: Changed, retry_after: Duration) -> Self {
        let args = args!["--jobs", paths.rent_jobs().display(), "--port", PORT];
        let file = paths.support.join("scripts.json");
        Self(Arc::new(Inner { helpers, file, args, retry_after, changed, state: Mutex::default() }))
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
    pub fn key(&self) -> io::Result<String> {
        let kept = fs::read(&self.0.file).ok().and_then(|bytes| serde_json::from_slice::<Value>(&bytes).ok());
        let key = kept.filter(|kept| kept["url"] == url()).and_then(|kept| Some(kept["key"].as_str()?.to_owned()));
        key.filter(|key| !key.is_empty()).map_or_else(|| self.make_key(), Ok)
    }

    fn make_key(&self) -> io::Result<String> {
        let key = format!("tml-postlab-{}", keyfile::generate()); // the SDK wants the "tml-"
        let new = self.0.file.with_extension("new");
        if let Some(dir) = new.parent() {
            fs::create_dir_all(dir)?;
        }
        let _ = fs::remove_file(&new); // cut off last time
        platform::create_private_file(&new)?.write_all(json!({"url": url(), "key": key}).to_string().as_bytes())?;
        fs::rename(&new, &self.0.file)?;
        Ok(key)
    }

    /// The old one stops working at once.
    pub fn new_key(&self) -> io::Result<()> {
        let key = self.make_key()?;
        self.send(&json!({"cmd": "key", "key": key}));
        Ok(())
    }

    /// The run ends, its script gets an error saying so, and its Mac is free.
    pub fn stop_run(&self, id: &str) {
        self.send(&json!({"cmd": "stop", "id": id}));
    }

    /// Which Macs there are now, all of them. It's only told when that's new.
    pub fn tell_macs(&self, mut list: Value) {
        list["cmd"] = "macs".into();
        let mut state = self.0.state.locked();
        if state.macs.as_ref() == Some(&list) {
            return;
        }
        if let Some(input) = &state.input {
            input.send(&list.to_string());
        }
        state.macs = Some(list);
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
            Err(e) => return Some(format!("its key can't be kept ({e})")),
        };
        let command = Command { with_input: true, ..(helpers.command)("postlab.gateway", args.clone()) };
        let mut child = match helpers.runner.start(command) {
            Ok(child) => child,
            Err(e) => return Some(e.reason()),
        };
        {
            let mut state = state.locked();
            child.input.send(&json!({"cmd": "key", "key": key}).to_string());
            if let Some(macs) = &state.macs {
                child.input.send(&macs.to_string());
            }
            state.input = Some(child.input.clone());
        }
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
                    thread::spawn(move || gateway.send(&answer(need.ask, desk.find_mac(&need))));
                }
                Ok(Line::NeedHelper(need)) => {
                    let none = || NotFound {
                        why: "No other Mac is idle.".into(),
                        room_gb: 0.0,
                        wait: false,
                        together: Vec::new(),
                        own: None,
                    };
                    self.send(&answer(need.ask, desk.find_helper(&need).ok_or_else(none)));
                }
                Ok(Line::Room { ask }) => {
                    let (gateway, desk) = (self.clone(), desk.clone());
                    thread::spawn(move || {
                        gateway.send(&json!({"cmd": "room", "ask": ask, "rooms_gb": desk.rooms_gb()}));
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

/// Where scripts find it.
pub fn url() -> String {
    format!("http://127.0.0.1:{PORT}")
}

fn answer(ask: u32, found: Result<Found, NotFound>) -> Value {
    let way = |Found { host, name, facts }: Found| {
        json!({
            "url": host.base_url(), "key": host.key, "id": host.endpoint_id, "name": name, "facts": facts,
        })
    };
    let mut answer = match found {
        Ok(found) => {
            let mut answer = way(found);
            answer["cmd"] = "use".into();
            answer
        }
        Err(NotFound { why, room_gb, wait, together, own }) => {
            let part = |CouldShare { mac, free }: CouldShare| {
                let mut part = way(mac);
                part["free"] = free.into();
                part
            };
            let together: Vec<Value> = together.into_iter().map(part).collect();
            let mut answer = json!({"cmd": "none", "why": why, "room_gb": room_gb, "wait": wait, "together": together});
            if let Some((own, allowed)) = own {
                (answer["own"], answer["own_allowed"]) = (part(own), allowed.into());
            }
            answer
        }
    };
    answer["ask"] = ask.into();
    answer
}
