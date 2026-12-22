//! Try it (SPEC-app-rent): keeps `postlab.recipes.chat` running while the pane is open. Each
//! message is asked on its own, and the two answers are matched to it by `id`.

use std::io;
use std::sync::{Arc, Mutex};
use std::thread;

use serde::{Deserialize, Serialize};
use serde_json::json;

use crate::args;
use crate::helpers::{Changed, Helpers};
use crate::hosts::HostConnection;
use crate::jobs::host_args;
use crate::process::{ProcessFailure, ProcessInput};
use crate::sync::LockExt;
use crate::words::error_text;

/// What Try it and Finish need about a finished job: where its session is, and the key.
#[derive(Clone, Debug, PartialEq)]
pub struct TryItTarget {
    pub host: HostConnection,
    pub base_model: String,
    pub session_id: String,
    pub sampler_path: String,
}

#[derive(Clone, Debug, PartialEq, Serialize)]
#[cfg_attr(test, derive(ts_rs::TS), ts(export, export_to = "core.ts"))]
pub struct Exchange {
    pub id: u32,
    pub prompt: String,
    pub base: Option<String>,
    pub finetuned: Option<String>,
    pub problem: Option<String>,
}

impl Exchange {
    pub fn is_waiting(&self) -> bool {
        self.base.is_none() && self.problem.is_none()
    }
}

#[derive(Clone, Debug, Default, PartialEq)]
pub struct Conversation {
    pub exchanges: Vec<Exchange>,
    pub running: bool,
    /// Why the helper can't answer (it died, or said something about no request in particular).
    pub problem: Option<String>,
}

impl Conversation {
    pub fn ask(&mut self, prompt: &str) -> u32 {
        let id = self.exchanges.last().map_or(1, |e| e.id + 1);
        self.exchanges.push(Exchange { id, prompt: prompt.into(), base: None, finetuned: None, problem: None });
        id
    }

    /// One answer line from the helper; lines for no known request are ignored.
    pub fn receive(&mut self, line: &str) {
        #[derive(Deserialize)]
        struct Answer {
            id: Option<u32>,
            #[serde(default)]
            base: String,
            #[serde(default)]
            finetuned: String,
            error: Option<Problem>,
        }
        #[derive(Deserialize)]
        struct Problem {
            code: String,
            message: String,
        }
        let Ok(answer) = serde_json::from_str::<Answer>(line) else { return };
        let problem = answer.error.map(|e| error_text(&e.code, &e.message));
        let Some(id) = answer.id else {
            self.problem = problem.or(self.problem.take());
            return;
        };
        let Some(exchange) = self.exchanges.iter_mut().find(|e| e.id == id) else { return };
        if problem.is_some() {
            exchange.problem = problem;
        } else {
            (exchange.base, exchange.finetuned) = (Some(answer.base), Some(answer.finetuned));
        }
    }

    fn ended(&mut self, result: Result<(), ProcessFailure>) {
        self.running = false;
        if let Err(e) = result {
            self.problem = Some(format!("The chat helper stopped: {}", e.reason()));
        }
        for exchange in self.exchanges.iter_mut().filter(|e| e.is_waiting()) {
            let why = self.problem.clone().unwrap_or_else(|| "The chat helper stopped before answering.".into());
            exchange.problem = Some(why);
        }
    }
}

#[derive(Clone)]
pub struct TryIt(Arc<Inner>);

struct Inner {
    helpers: Helpers,
    target: TryItTarget,
    changed: Changed,
    conversation: Mutex<Conversation>,
    helper: Mutex<Option<(u32, ProcessInput)>>,
}

impl TryIt {
    pub fn new(helpers: Helpers, target: TryItTarget, changed: Changed) -> Self {
        let (conversation, helper) = (Mutex::default(), Mutex::default());
        Self(Arc::new(Inner { helpers, target, changed, conversation, helper }))
    }

    pub fn conversation(&self) -> Conversation {
        self.0.conversation.locked().clone()
    }

    fn change<T>(&self, change: impl FnOnce(&mut Conversation) -> T) -> T {
        let result = change(&mut self.0.conversation.locked());
        (self.0.changed)();
        result
    }

    /// Starts the helper, unless it's running. It's started again after it died.
    pub fn start(&self) -> io::Result<()> {
        let Inner { helpers, target, helper, .. } = &*self.0;
        let mut helper = helper.locked();
        if helper.is_some() {
            return Ok(());
        }
        let (mut args, key_file) = host_args(helpers, &target.host)?;
        args.extend(args!["--sampler-path", target.sampler_path, "--base-model", target.base_model]);
        let mut command = (helpers.command)("postlab.recipes.chat", args);
        command.delete_after_exit.push(key_file);
        command.with_input = true;
        let mut child = match helpers.runner.start(command) {
            Ok(child) => child,
            Err(e) => {
                self.change(|c| c.ended(Err(e)));
                return Ok(());
            }
        };
        *helper = Some((child.pid, child.input.clone()));
        self.change(|c| {
            c.running = true;
            c.problem = None;
        });
        let model = self.clone();
        thread::spawn(move || {
            for line in &mut child {
                model.change(|c| c.receive(&line));
            }
            let result = child.finish();
            *model.0.helper.locked() = None;
            model.change(|c| c.ended(result));
        });
        Ok(())
    }

    /// Asks both models. False (and nothing sent) for blank text or when the helper isn't running.
    pub fn send(&self, text: &str) -> bool {
        let prompt = text.trim();
        let input = self.0.helper.locked().as_ref().map(|(_, input)| input.clone());
        let Some(input) = input.filter(|_| !prompt.is_empty()) else { return false };
        let id = self.change(|c| c.ask(prompt));
        let request = json!({"id": id, "messages": [{"role": "user", "content": prompt}]});
        let sent = input.send(&request.to_string());
        if !sent {
            self.change(|c| {
                if let Some(e) = c.exchanges.iter_mut().find(|e| e.id == id) {
                    e.problem = Some("Couldn't reach the chat helper.".into());
                }
            });
        }
        sent
    }

    /// Closing the pane: end of input, so the helper exits; SIGTERM as a backstop.
    pub fn stop(&self) {
        let helper = self.0.helper.locked().clone();
        if let Some((pid, input)) = helper {
            input.close();
            self.0.helpers.runner.stop(pid, None);
        }
    }
}
