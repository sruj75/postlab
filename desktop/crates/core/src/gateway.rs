//! Runs `postlab.gateway` while PostLab is open (SPEC-gateway): scripts talk to it as if it were
//! Tinker. It's told which Macs there are, and says how each run goes. Their keys only pass through its
//! private stdin. The key that scripts show it is in a file that only this user can read, where
//! `postlab` finds it.

use std::fs;
use std::io::{self, Write};
use std::path::PathBuf;
use std::sync::{Arc, Mutex};
use std::thread;
use std::time::Duration;

use serde::Deserialize;
use serde_json::{Value, json};

use crate::args;
use crate::events::ProgressEvent;
use crate::helpers::{Changed, Helpers};
use crate::keyfile;
use crate::paths::AppPaths;
use crate::platform;
use crate::process::{Command, ProcessInput};
use crate::sync::LockExt;

/// Written into people's scripts and shell settings, so it never changes by itself.
pub const PORT: u16 = 8791;

/// What the gateway tells the rest of PostLab.
pub trait Desk: Send + Sync {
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
