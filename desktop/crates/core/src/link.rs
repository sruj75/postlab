//! Runs `postlab.link` while any host is paired (SPEC-network): it gives each host a localhost
//! port, which status, jobs, Try it and Finish all go through. If it dies it's started again with
//! the same ports, so a running job only sees a dropped connection, which it retries.

use std::collections::{BTreeSet, HashMap};
use std::sync::{Arc, Mutex};
use std::thread;
use std::time::Duration;

use serde::Deserialize;

use crate::args;
use crate::helpers::{Changed, Helpers};
use crate::hosts::{HostLinks, HostPath, PathKind};
use crate::keyfile;
use crate::process::{Command, ProcessFailure, ProcessInput};
use crate::secrets::{Secrets, load_or_create};
use crate::sync::LockExt;

/// What hosts know this Mac by, so it's the same at every start.
pub const IDENTITY_ACCOUNT: &str = "link-identity";

#[derive(Clone)]
pub struct Links(Arc<Inner>);

struct Inner {
    helpers: Helpers,
    keys: Arc<dyn Secrets>,
    retry_after: Duration,
    changed: Changed,
    state: Mutex<State>,
}

#[derive(Default)]
struct State {
    wanted: BTreeSet<String>,
    ports: HashMap<String, u16>,
    paths: HashMap<String, HostPath>,
    problem: Option<String>,
    running: bool,
    /// Bumped on every stop, so a helper we've let go of can't touch the new one's links.
    generation: u64,
    helper: Option<(u32, ProcessInput)>,
    /// Helpers in a row that ended before opening a link.
    failures: u32,
}

impl State {
    // An ID is 64 hex digits (checked by `PairingCode`), so it needs no escaping.
    fn open(&self, id: &str) {
        let port = self.ports.get(id).copied().unwrap_or(0);
        self.send(&format!(r#"{{"cmd":"open","id":"{id}","port":{port}}}"#));
    }

    fn close(&self, id: &str) {
        self.send(&format!(r#"{{"cmd":"close","id":"{id}"}}"#));
    }

    fn send(&self, line: &str) {
        if let Some((_, input)) = &self.helper {
            input.send(line);
        }
    }
}

#[derive(Deserialize)]
struct Line {
    event: String,
    id: String,
    port: Option<u16>,
    /// "direct", "relay" or "none".
    kind: Option<String>,
    rtt_ms: Option<f64>,
    message: Option<String>,
}

impl Links {
    pub fn new(helpers: Helpers, keys: Arc<dyn Secrets>, changed: Changed) -> Self {
        Self::with_retry(helpers, keys, changed, Duration::from_millis(500))
    }

    pub fn with_retry(helpers: Helpers, keys: Arc<dyn Secrets>, changed: Changed, retry_after: Duration) -> Self {
        Self(Arc::new(Inner { helpers, keys, retry_after, changed, state: Mutex::default() }))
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
            let command = self.command();
            let started = {
                let mut state = state.locked();
                if state.generation != generation {
                    return;
                }
                let started = command.and_then(|command| helpers.runner.start(command));
                if let Ok(child) = &started {
                    state.helper = Some((child.pid, child.input.clone()));
                    state.wanted.iter().for_each(|id| state.open(id));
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
                state.paths.clear();
                state.failures += 1;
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
        let mut state = self.0.state.locked();
        if state.generation != generation || !state.wanted.contains(&line.id) {
            return false;
        }
        match line.event.as_str() {
            "link_open" => {
                if let Some(port) = line.port {
                    state.ports.insert(line.id, port);
                }
                state.failures = 0;
                state.problem = None;
            }
            // Another app took the port while the helper was down: any other one will do.
            "link_error" if state.ports.remove(&line.id).is_some() => state.open(&line.id),
            "link_error" => {
                let why = line.message.unwrap_or_else(|| "no details".into());
                state.problem = Some(format!("Couldn't make a connection to this host: {why}"));
            }
            "path" => match line.kind.as_deref().and_then(PathKind::named) {
                Some(kind) => {
                    state.paths.insert(line.id, HostPath { kind, rtt_ms: line.rtt_ms });
                }
                None => {
                    state.paths.remove(&line.id);
                }
            },
            _ => return false,
        }
        true
    }
}

impl HostLinks for Links {
    fn keep(&self, endpoint_ids: BTreeSet<String>) {
        let Inner { helpers, state, .. } = &*self.0;
        let mut state = state.locked();
        let before = std::mem::replace(&mut state.wanted, endpoint_ids);
        for id in before.difference(&state.wanted.clone()) {
            state.ports.remove(id);
            state.paths.remove(id);
            state.close(id);
        }
        if state.wanted.is_empty() {
            state.generation += 1;
            state.running = false;
            state.failures = 0;
            state.problem = None;
            if let Some((pid, input)) = state.helper.take() {
                input.close();
                helpers.runner.stop(pid, None);
            }
        } else if state.running {
            state.wanted.difference(&before).for_each(|id| state.open(id));
        } else {
            state.running = true;
            let (links, generation) = (self.clone(), state.generation);
            thread::spawn(move || links.run(generation));
        }
    }

    fn port(&self, endpoint_id: &str) -> Option<u16> {
        self.0.state.locked().ports.get(endpoint_id).copied()
    }

    fn path(&self, endpoint_id: &str) -> Option<HostPath> {
        self.0.state.locked().paths.get(endpoint_id).copied()
    }

    fn problem(&self) -> Option<String> {
        self.0.state.locked().problem.clone()
    }
}
