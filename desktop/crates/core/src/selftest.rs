//! Self-test (SPEC-app-shell): this Mac fine-tunes for itself. The engine runs on a random local
//! port with a throwaway key, `postlab.app.selftest` trains against it, and both are gone afterwards.

use std::fs;
use std::io;
use std::path::{Path, PathBuf};
use std::sync::{Arc, Mutex};
use std::thread;

use serde::{Deserialize, Serialize};
use time::OffsetDateTime;
use time::format_description::well_known::Rfc3339;

use crate::args;
use crate::events::{Compare, Done, EngineEvent, JobHost, ProgressEvent};
use crate::files::write_atomic;
use crate::helpers::{Changed, Helpers};
use crate::hosts::now;
use crate::keyfile;
use crate::pirate::is_pirate;
use crate::process::ProcessFailure;
use crate::sync::LockExt;

const ADAPTER_FILES: [&str; 2] = ["adapter_model.safetensors", "adapter_config.json"];
const QUESTIONS: usize = 5;

/// SPEC-recipes success criteria 1 to 3, nothing more and nothing less.
#[derive(Clone, Debug, PartialEq, Serialize)]
pub struct Checks {
    /// `final_loss < first_loss × 0.6`.
    pub loss_dropped: bool,
    /// The adapter folder holds both files.
    pub adapter_saved: bool,
    /// At least 4 of 5 fine-tuned answers are pirate, and at most 1 of 5 base answers.
    pub learned_behavior: bool,
    pub finetuned_pirate: usize,
    pub base_pirate: usize,
    pub answers: usize,
    pub first_loss: Option<f64>,
    pub final_loss: Option<f64>,
}

#[derive(Clone, Debug, PartialEq, Eq, Serialize)]
#[cfg_attr(test, derive(ts_rs::TS), ts(export, export_to = "core.ts"))]
pub struct CheckRow {
    pub title: &'static str,
    pub passed: bool,
    pub detail: String,
}

impl Checks {
    pub fn new(done: Option<&Done>, adapter_dir: Option<&Path>, answers: &[Compare]) -> Self {
        let pirates = |answer: fn(&Compare) -> &str| answers.iter().filter(|a| is_pirate(answer(a))).count();
        let (finetuned_pirate, base_pirate) = (pirates(|a| &a.finetuned), pirates(|a| &a.base));
        Self {
            loss_dropped: done
                .is_some_and(|d| d.first_loss.zip(d.final_loss).is_some_and(|(first, last)| last < first * 0.6)),
            adapter_saved: adapter_dir.is_some_and(|dir| ADAPTER_FILES.iter().all(|f| dir.join(f).is_file())),
            learned_behavior: answers.len() == QUESTIONS && finetuned_pirate >= 4 && base_pirate <= 1,
            finetuned_pirate,
            base_pirate,
            answers: answers.len(),
            first_loss: done.and_then(|d| d.first_loss),
            final_loss: done.and_then(|d| d.final_loss),
        }
    }

    pub fn passed(&self) -> bool {
        self.loss_dropped && self.adapter_saved && self.learned_behavior
    }

    /// With the titles from SPEC-app-shell.
    pub fn rows(&self) -> [CheckRow; 3] {
        let Self { finetuned_pirate, base_pirate, answers, .. } = self;
        let loss = match (self.first_loss, self.final_loss) {
            (Some(first), Some(last)) => {
                format!("{first:.2} → {last:.2} ({:.0}% lower)", (1.0 - last / first) * 100.0)
            }
            _ => "no result".into(),
        };
        let files = if self.adapter_saved { ADAPTER_FILES.join(" and ") } else { "adapter files missing".into() };
        let learned = format!("Fine-tuned {finetuned_pirate} of {answers} pirate, base {base_pirate} of {answers}");
        [
            CheckRow { title: "Loss dropped by at least 40%", passed: self.loss_dropped, detail: loss },
            CheckRow { title: "Adapter saved", passed: self.adapter_saved, detail: files },
            CheckRow { title: "Learned the behavior (4 or more of 5)", passed: self.learned_behavior, detail: learned },
        ]
    }
}

#[derive(Clone, Debug, Default, PartialEq)]
pub enum Phase {
    #[default]
    Idle,
    StartingEngine,
    Training,
    Finished,
    Failed(String),
}

/// One Self-test: the newest, or nothing yet.
#[derive(Clone, Debug, Default, PartialEq)]
pub struct Run {
    pub phase: Phase,
    pub steps: u32,
    /// Step and loss.
    pub points: Vec<(u32, f64)>,
    pub host: Option<JobHost>,
    pub answers: Vec<Compare>,
    pub adapter_dir: Option<PathBuf>,
    pub done: Option<Done>,
    /// Once the job has finished; None while it runs and after a failure.
    pub checks: Option<Checks>,
    /// Seconds since 1970.
    pub started_at: f64,
    pub ended_at: Option<f64>,
    /// Where the report was saved.
    pub report: Option<PathBuf>,
}

impl Run {
    pub fn is_running(&self) -> bool {
        matches!(self.phase, Phase::StartingEngine | Phase::Training)
    }

    fn apply(&mut self, event: ProgressEvent) {
        match event {
            ProgressEvent::Started { host, .. } => self.host = host,
            ProgressEvent::Step(step) => self.points.extend(step.loss.map(|loss| (step.step, loss))),
            ProgressEvent::Adapter { dir, .. } => self.adapter_dir = Some(dir),
            ProgressEvent::Compare(answer) => self.answers.push(answer),
            ProgressEvent::Done(done) => {
                self.checks = Some(Checks::new(Some(&done), self.adapter_dir.as_deref(), &self.answers));
                self.done = Some(done);
                self.phase = Phase::Finished;
            }
            ProgressEvent::Error { code, message } => self.phase = Phase::Failed(format!("{code}: {message}")),
            _ => {}
        }
    }
}

/// What a Self-test saves to `selftest-<date>.json` (SPEC-app-shell).
#[derive(Serialize)]
struct Report<'a> {
    #[serde(with = "time::serde::rfc3339")]
    date: OffsetDateTime,
    app_version: &'a str,
    phase: String,
    passed: bool,
    steps: u32,
    elapsed_s: Option<f64>,
    host: &'a Option<JobHost>,
    checks: &'a Option<Checks>,
    first_loss: Option<f64>,
    final_loss: Option<f64>,
    losses: Vec<f64>,
    answers: Vec<ReportAnswer<'a>>,
}

#[derive(Serialize)]
struct ReportAnswer<'a> {
    #[serde(flatten)]
    answer: &'a Compare,
    base_pirate: bool,
    finetuned_pirate: bool,
}

/// Saves what `run` came to, and says where.
pub fn save_report(run: &Run, app_version: &str, date: OffsetDateTime, dir: &Path) -> io::Result<PathBuf> {
    let date = date.replace_nanosecond(0).unwrap_or(date);
    let report = Report {
        date,
        app_version,
        phase: match &run.phase {
            Phase::Failed(why) => format!("failed: {why}"),
            Phase::Finished => "finished".into(),
            _ => "running".into(),
        },
        passed: run.phase == Phase::Finished && run.checks.as_ref().is_some_and(Checks::passed),
        steps: run.steps,
        elapsed_s: run.ended_at.map(|end| ((end - run.started_at) * 10.0).round() / 10.0),
        host: &run.host,
        checks: &run.checks,
        first_loss: run.done.as_ref().and_then(|d| d.first_loss),
        final_loss: run.done.as_ref().and_then(|d| d.final_loss),
        losses: run.points.iter().map(|(_, loss)| *loss).collect(),
        answers: run
            .answers
            .iter()
            .map(|answer| ReportAnswer {
                answer,
                base_pirate: is_pirate(&answer.base),
                finetuned_pirate: is_pirate(&answer.finetuned),
            })
            .collect(),
    };
    let stamp = date.format(&Rfc3339).map_err(io::Error::other)?.replace(':', "-");
    let path = dir.join(format!("selftest-{stamp}.json"));
    write_atomic(&path, &serde_json::to_vec_pretty(&report)?)?;
    Ok(path)
}

/// When the newest saved Self-test ran, and whether it passed.
#[derive(Clone, Debug, PartialEq, Eq, Deserialize)]
pub struct LastTest {
    #[serde(with = "time::serde::rfc3339")]
    pub date: OffsetDateTime,
    pub passed: bool,
}

pub fn last_test(dir: &Path) -> Option<LastTest> {
    let names = fs::read_dir(dir).ok()?.flatten().filter_map(|entry| entry.file_name().into_string().ok());
    // The names sort by date.
    let newest = names.filter(|name| name.starts_with("selftest-") && name.ends_with(".json")).max()?;
    serde_json::from_slice(&fs::read(dir.join(newest)).ok()?).ok()
}

#[derive(Clone)]
pub struct SelfTest(Arc<Inner>);

struct Inner {
    helpers: Helpers,
    dataset: PathBuf,
    reports: PathBuf,
    app_version: String,
    changed: Changed,
    state: Mutex<State>,
    /// Held for a whole run, until its children are gone: the next one clears the job folder.
    one_at_a_time: Mutex<()>,
}

#[derive(Default)]
struct State {
    /// Which run this is, so one that's still shutting down can't change the next.
    number: u32,
    run: Run,
    cancelled: bool,
    pids: Vec<u32>,
}

impl SelfTest {
    /// `dataset` is the bundled pirate examples; reports are saved in `reports`.
    pub fn new(helpers: Helpers, dataset: PathBuf, reports: PathBuf, app_version: &str, changed: Changed) -> Self {
        let (state, one_at_a_time) = (Mutex::default(), Mutex::default());
        let app_version = app_version.into();
        Self(Arc::new(Inner { helpers, dataset, reports, app_version, changed, state, one_at_a_time }))
    }

    pub fn run(&self) -> Run {
        self.0.state.locked().run.clone()
    }

    pub fn start(&self, steps: u32) {
        let number = {
            let mut state = self.0.state.locked();
            if state.run.is_running() {
                return;
            }
            let run = Run { phase: Phase::StartingEngine, steps, started_at: now(), ..Run::default() };
            *state = State { number: state.number + 1, run, ..State::default() };
            state.number
        };
        (self.0.changed)();
        let test = self.clone();
        thread::spawn(move || {
            let _alone = test.0.one_at_a_time.locked();
            if let Err(why) = test.train(number, steps) {
                test.change(number, |run| run.phase = Phase::Failed(why));
            }
        });
    }

    pub fn cancel(&self) {
        let pids = {
            let mut state = self.0.state.locked();
            state.cancelled = true;
            std::mem::take(&mut state.pids)
        };
        pids.into_iter().for_each(|pid| self.0.helpers.runner.stop(pid, None));
    }

    /// Once a run has ended it stays as it ended: whatever its children still say comes too late.
    /// The report is saved right then, while the training may still be shutting down. Cancelling and
    /// quitting say nothing about this Mac, so they leave the last report as the newest.
    fn change(&self, number: u32, change: impl FnOnce(&mut Run)) {
        let ended = {
            let mut state = self.0.state.locked();
            let State { run, cancelled, number: current, .. } = &mut *state;
            if number != *current || !run.is_running() {
                return;
            }
            change(run);
            if !run.is_running() {
                run.ended_at = Some(now());
            }
            let cancelled = *cancelled && matches!(run.phase, Phase::Failed(_));
            if cancelled {
                run.phase = Phase::Failed("cancelled".into());
            }
            (!run.is_running() && !cancelled && !self.0.helpers.runner.is_closed()).then(|| run.clone())
        };
        if let Some(run) = ended {
            let saved = save_report(&run, &self.0.app_version, OffsetDateTime::now_utc(), &self.0.reports);
            if let Err(e) = &saved {
                crate::applog::note(&format!("couldn't save the Self-test's report: {e}"));
            }
            let mut state = self.0.state.locked();
            if number == state.number {
                state.run.report = saved.ok();
            }
        }
        (self.0.changed)();
    }

    /// Notes a child to stop on Cancel, which may have come before we knew its pid.
    fn started(&self, pid: u32) {
        let cancelled = {
            let mut state = self.0.state.locked();
            state.pids.push(pid);
            state.cancelled
        };
        if cancelled {
            self.0.helpers.runner.stop(pid, None);
        }
    }

    fn train(&self, number: u32, steps: u32) -> Result<(), String> {
        let helpers = &self.0.helpers;
        // A fresh job folder each run, cleared before anything starts so nothing stale is read.
        let job_dir = helpers.run_dir.join("selftest-job");
        let _ = fs::remove_dir_all(&job_dir);
        // Each child gets its own copy of the key, deleted the moment that child exits.
        let key = keyfile::generate();
        let key_file =
            || keyfile::write(&key, &helpers.run_dir).map_err(|e| format!("could not write the key file: {e}"));

        let engine_key = key_file()?;
        let mut command = (helpers.command)("postlab.engine", args!["--key-file", engine_key.display(), "--port", 0]);
        command.delete_after_exit.push(engine_key);
        let mut engine =
            helpers.runner.start(command).map_err(|e| format!("the engine couldn't start: {}", e.reason()))?;
        let engine_pid = engine.pid;
        self.started(engine_pid);
        let port = engine.find_map(|line| match EngineEvent::parse(&line) {
            Some(EngineEvent::Ready { port }) => Some(port),
            _ => None,
        });
        let Some(port) = port else {
            return Err(match engine.finish() {
                Err(e @ ProcessFailure::Exited { code, .. }) => {
                    format!("the engine stopped (exit code {code}): {}", e.reason())
                }
                _ => "the engine stopped".into(),
            });
        };
        // Its output is read for its whole life, or it would block on a full pipe.
        let engine = thread::spawn(move || engine.finish());
        let result = self.run_training(number, steps, port, &job_dir, key_file);
        helpers.runner.stop(engine_pid, None);
        let _ = engine.join();
        result
    }

    fn run_training(
        &self,
        number: u32,
        steps: u32,
        port: u16,
        job_dir: &Path,
        key_file: impl Fn() -> Result<PathBuf, String>,
    ) -> Result<(), String> {
        let Inner { helpers, dataset, .. } = &*self.0;
        self.change(number, |run| run.phase = Phase::Training);
        let key_file = key_file()?;
        let mut args = args!["--host", format!("http://127.0.0.1:{port}"), "--key-file", key_file.display()];
        args.extend(args!["--data", dataset.display(), "--steps", steps, "--out", job_dir.display()]);
        args.push("--close-at-end".into()); // leaves nothing behind on the host
        let mut command = (helpers.command)("postlab.app.selftest", args);
        command.delete_after_exit.push(key_file);
        let mut training =
            helpers.runner.start(command).map_err(|e| format!("the job couldn't start: {}", e.reason()))?;
        self.started(training.pid);
        // Other lines are in the training's log, and never fatal.
        for event in training.by_ref().filter_map(|line| ProgressEvent::parse(&line)) {
            self.change(number, |run| run.apply(event));
        }
        match training.finish() {
            Ok(()) => Err("the job ended without a result".into()), // unless it had one: see `change`
            Err(e @ ProcessFailure::Exited { code, .. }) => {
                Err(format!("the job stopped (exit code {code}): {}", e.reason()))
            }
            Err(e) => Err(format!("the job failed: {}", e.reason())),
        }
    }
}
