//! Runs from code as the gateway tells of them, and the list of past ones from their folders. Jobs of
//! the form, which 0.5 had, are still read (SPEC-app-rent: Job view, Jobs).

use std::collections::{BTreeMap, HashMap, HashSet};
use std::ffi::OsString;
use std::fs;
use std::io;
use std::path::{Path, PathBuf};
use std::sync::{Arc, Mutex};

use serde::{Deserialize, Serialize};
use time::OffsetDateTime;

use crate::args;
use crate::events::{Compare, Done, JobHost, ProgressEvent, Trained, Wrote};
use crate::files::write_atomic;
use crate::helpers::{Changed, Helpers};
use crate::hosts::HostConnection;
use crate::keyfile;
use crate::sync::LockExt;
use crate::tryit::{TryIt, TryItTarget};
use crate::words::error_text;

/// `<job>/job.json`: what progress events don't say. No key, no dataset contents. 0.2 wrote
/// the same file.
#[derive(Clone, Debug, PartialEq, Serialize, Deserialize)]
pub struct JobMeta {
    pub job_id: String,
    pub base_model: String,
    /// Empty until a Mac has the run.
    #[serde(default)]
    pub host_name: String,
    /// The host's endpoint ID: its name can change, and its localhost port does. None from 0.2.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub host_id: Option<String>,
    /// Empty for a run from code, and `steps` 0: only the script knows.
    #[serde(default)]
    pub dataset_name: String,
    #[serde(default)]
    pub steps: u32,
    #[serde(with = "time::serde::rfc3339")]
    pub created_at: OffsetDateTime,
    /// When Finish deleted this job's data on the host (None: still there, or expired).
    #[serde(default, with = "time::serde::rfc3339::option", skip_serializing_if = "Option::is_none")]
    pub finished_at: Option<OffsetDateTime>,
    /// Only jobs of 0.5's form say the first two.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub batch_size: Option<u32>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub learning_rate: Option<f64>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub rank: Option<u32>,
    /// "code" for a run that a script started, through the gateway.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub source: Option<String>,
    /// As the script calls itself.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub name: Option<String>,
    /// When the Mac was freed of a run that was cut off. Its saved states are still there.
    #[serde(default, with = "time::serde::rfc3339::option", skip_serializing_if = "Option::is_none")]
    pub freed_at: Option<OffsetDateTime>,
    /// What else the gateway wrote. Kept as it is.
    #[serde(flatten)]
    pub more: serde_json::Map<String, serde_json::Value>,
}

impl JobMeta {
    /// How a run learns from its answers, for people. None: it learns from examples.
    pub fn learns_with(&self) -> Option<&str> {
        match self.more.get("loss")?.as_str()? {
            "cross_entropy" => None,
            // Its maker hasn't published all of it (SPEC-rl).
            "stable_reinforce" => Some("PostLab's version of StableReinforce"),
            "importance_sampling" => Some("Importance sampling"),
            "ppo" => Some("PPO"),
            "cispo" => Some("CISPO"),
            "dro" => Some("DRO"),
            "gspo" => Some("GSPO"),
            other => Some(other),
        }
    }

    pub fn is_code(&self) -> bool {
        self.source.as_deref() == Some("code")
    }

    /// Nothing is trained in it: a model is only asked.
    pub fn only_asks(&self) -> bool {
        self.more.get("only_asks").is_some_and(|asks| asks == true)
    }

    pub fn read(folder: &Path) -> Option<Self> {
        serde_json::from_slice(&fs::read(folder.join("job.json")).ok()?).ok()
    }

    pub fn write(&self, folder: &Path) -> io::Result<()> {
        write_atomic(&folder.join("job.json"), &serde_json::to_vec_pretty(self)?)
    }
}

/// Now, in whole seconds of UTC: as 0.2 wrote it.
pub(crate) fn whole_second() -> OffsetDateTime {
    OffsetDateTime::now_utc().replace_nanosecond(0).unwrap_or(OffsetDateTime::UNIX_EPOCH)
}

#[derive(Clone, Debug, PartialEq)]
pub enum Phase {
    Starting,
    Running,
    Done,
    Failed {
        code: String,
        message: String,
    },
    Cancelled,
    /// No `done` or `error` line, and not running any more (e.g. the app quit mid-job).
    Stopped,
}

impl Phase {
    pub fn is_running(&self) -> bool {
        matches!(self, Self::Starting | Self::Running)
    }

    pub fn word(&self) -> &'static str {
        match self {
            Self::Done => "Done",
            Self::Failed { .. } => "Failed",
            Self::Cancelled => "Cancelled",
            Self::Stopped => "Stopped",
            Self::Starting | Self::Running => "Running",
        }
    }
}

#[derive(Clone, Copy, Debug, PartialEq, Serialize)]
pub struct Point {
    pub step: u32,
    pub loss: Option<f64>,
    #[serde(skip)]
    pub tokens: u64,
    #[serde(skip)]
    pub elapsed: f64,
    #[serde(skip)]
    pub examples: Option<u32>,
    #[serde(skip)]
    pub lr: f64,
    #[serde(skip)]
    pub time: Option<StepTime>,
}

/// The gain is an average of these.
const TRAINED_KEPT: usize = 10;

/// Seconds, and together the whole step.
#[derive(Clone, Copy, Debug, PartialEq)]
pub struct StepTime {
    pub writing: f64,
    pub mac: f64,
    pub sending: f64,
    pub script: f64,
}

/// On the Mac that trained it.
#[derive(Clone, Debug, PartialEq)]
pub struct Saved {
    pub step: u32,
    pub path: String,
    pub kind: Option<String>,
    pub time: Option<OffsetDateTime>,
}

/// What the loss says so far, by a fixed rule. It never claims the model is good.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Trend {
    TooEarly,
    Learning,
    Flat,
    /// The loss is. Or the reward goes down.
    GoingUp,
}

impl Trend {
    pub fn words(self) -> &'static str {
        match self {
            Self::TooEarly => "Too early to tell",
            Self::Learning => "Learning well",
            Self::Flat => "Not much change yet",
            Self::GoingUp => "Going the wrong way",
        }
    }
}

/// One job, fed by progress events, live or read back from `progress.jsonl`.
#[derive(Clone, Debug, PartialEq)]
pub struct Job {
    pub id: String,
    pub phase: Phase,
    /// Stop was pressed; the gateway is closing its host session.
    pub cancelling: bool,
    pub total_steps: Option<u32>,
    pub examples: Option<u64>,
    pub points: Vec<Point>,
    /// Step and loss, on examples that aren't trained on.
    pub held_out: Vec<(u32, f64)>,
    /// The script's, by its own names.
    pub own_numbers: BTreeMap<String, Vec<(u32, f64)>>,
    /// The answers written for each step, the last of them perhaps not all yet.
    pub wrote: Vec<Wrote>,
    /// Who trained the latest steps, if they were several, or why it's one.
    pub trained: Vec<Trained>,
    pub checkpoints: Vec<u32>,
    pub saved: Vec<Saved>,
    pub resumed_from: Option<u32>,
    /// The host is out of reach (`unavailable`, only in the job's view), or there's none: `no_mac`,
    /// `moving`, `lent` or `own_mac`. It goes on by itself later.
    pub waiting: Option<String>,
    /// More about it, in words.
    pub why_waiting: Option<String>,
    /// Where a run from code went on at another Mac.
    pub moves: Vec<Move>,
    /// The connection is too slow to keep a copy of it here.
    pub cant_move: bool,
    pub adapter_dir: Option<PathBuf>,
    pub compares: Vec<Compare>,
    pub done: Option<Done>,
    /// The latest one it opened on the host.
    pub session: Option<String>,
    pub host: Option<JobHost>,
    /// Not only lent it.
    lost_its_mac: bool,
    /// Bytes and seconds, once the adapter is here.
    arrived: Option<(u64, f64)>,
    /// Points before this index are from before the last resume: not used for the pace.
    pace_from: usize,
}

/// A run from code that lost its Mac.
#[derive(Clone, Debug, PartialEq)]
pub struct Move {
    pub step: u32,
    /// Steps before it that were done twice.
    pub again: u32,
    pub host: JobHost,
    /// Numbers may differ in the last digits from here on.
    pub other_chip: bool,
}

impl Job {
    const PACE_STEPS: usize = 10;

    pub fn new(id: impl Into<String>) -> Self {
        Self {
            id: id.into(),
            phase: Phase::Starting,
            cancelling: false,
            total_steps: None,
            examples: None,
            points: Vec::new(),
            held_out: Vec::new(),
            own_numbers: BTreeMap::new(),
            wrote: Vec::new(),
            trained: Vec::new(),
            checkpoints: Vec::new(),
            saved: Vec::new(),
            resumed_from: None,
            waiting: None,
            why_waiting: None,
            moves: Vec::new(),
            cant_move: false,
            adapter_dir: None,
            compares: Vec::new(),
            done: None,
            session: None,
            host: None,
            lost_its_mac: false,
            arrived: None,
            pace_from: 0,
        }
    }

    pub fn current_step(&self) -> u32 {
        self.points.last().map_or(0, |p| p.step)
    }

    fn glance(&self) -> Glance {
        const MOST: usize = 40;
        let losses: Vec<f64> = self.points.iter().filter_map(|point| point.loss).collect();
        let rewards = self.rewards();
        let reward = rewards.last().copied();
        let curve = if reward.is_some() { &rewards } else { &losses };
        let share = curve.len().div_ceil(MOST).max(1);
        Glance {
            step: self.current_step(),
            loss: losses.last().copied(),
            curve: curve.chunks(share).map(|some| some.iter().sum::<f64>() / some.len() as f64).collect(),
            reward,
        }
    }

    /// Of the answers it learns from, by the script's own scoring. Empty: it said none.
    pub fn rewards(&self) -> Vec<f64> {
        self.own_numbers.get("reward").into_iter().flatten().map(|(_, reward)| *reward).collect()
    }

    pub fn progress_text(&self) -> String {
        let step = self.current_step();
        let step = self.total_steps.map_or_else(|| format!("step {step}"), |total| format!("step {step} of {total}"));
        if self.is_waiting() { format!("Waiting at {step}") } else { step.replacen('s', "S", 1) }
    }

    pub fn is_waiting(&self) -> bool {
        self.phase.is_running() && self.waiting.is_some()
    }

    /// "65 MB in 15 s": how the adapter's download went.
    pub fn download_text(&self) -> Option<String> {
        let (bytes, seconds) = self.arrived?;
        let took = if seconds < 90.0 { format!("{seconds:.0} s") } else { format!("{:.0} min", seconds / 60.0) };
        Some(format!("{:.0} MB in {took}", bytes as f64 / 1e6))
    }

    /// The last few steps, for the pace.
    fn window(&self) -> Option<(&Point, &Point, &[Point])> {
        let from = self.pace_from.max(self.points.len().saturating_sub(Self::PACE_STEPS + 1));
        let recent = &self.points[from..];
        let (first, rest) = recent.split_first()?;
        Some((first, rest.last()?, rest))
    }

    pub fn seconds_per_step(&self) -> Option<f64> {
        let (first, last, _) = self.window()?;
        (last.step > first.step).then(|| (last.elapsed - first.elapsed) / f64::from(last.step - first.step))
    }

    pub fn tokens_per_second(&self) -> Option<f64> {
        if self.is_waiting() {
            return None;
        }
        let (first, last, rest) = self.window()?;
        let tokens: u64 = rest.iter().map(|p| p.tokens).sum();
        (last.elapsed > first.elapsed).then(|| tokens as f64 / (last.elapsed - first.elapsed))
    }

    /// Seconds left, while training.
    pub fn eta(&self) -> Option<f64> {
        if !self.phase.is_running() || self.is_waiting() {
            return None;
        }
        let left = self.total_steps?.saturating_sub(self.current_step());
        Some(f64::from(left) * self.seconds_per_step()?)
    }

    /// The average of the first 3 losses against the last 5: 10% lower counts as learning, 5%
    /// higher as going up. It says nothing before step 10. With rewards it's about those: they jump
    /// from step to step, so it takes 5 against 5, and a tenth of the larger one either way.
    pub fn trend(&self) -> Trend {
        let rewards = self.rewards();
        if !rewards.is_empty() {
            let mean = |some: &[f64]| some.iter().sum::<f64>() / some.len() as f64;
            if rewards.len() < 10 {
                return Trend::TooEarly;
            }
            let (first, last) = (mean(&rewards[..5]), mean(&rewards[rewards.len() - 5..]));
            return match (last - first) / first.abs().max(last.abs()).max(f64::MIN_POSITIVE) {
                c if c >= 0.1 => Trend::Learning,
                c if c <= -0.1 => Trend::GoingUp,
                _ => Trend::Flat,
            };
        }
        let losses: Vec<f64> = self.points.iter().filter_map(|p| p.loss).collect();
        if losses.len() < 10 {
            return Trend::TooEarly;
        }
        let mean = |losses: &[f64]| losses.iter().sum::<f64>() / losses.len() as f64;
        let change = mean(&losses[losses.len() - 5..]) / mean(&losses[..3]);
        match change {
            c if c <= 0.9 => Trend::Learning,
            c if c >= 1.05 => Trend::GoingUp,
            _ => Trend::Flat,
        }
    }

    pub fn failure_text(&self) -> Option<String> {
        let Phase::Failed { code, message } = &self.phase else { return None };
        Some(error_text(code, message))
    }

    pub fn apply(&mut self, event: ProgressEvent) {
        match event {
            // The self-test says these.
            ProgressEvent::Validated { .. } | ProgressEvent::Download { .. } => {}
            ProgressEvent::Started { steps, examples, host, .. } => {
                (self.total_steps, self.examples) = (steps, examples);
                (self.host, self.waiting) = (host, None);
                self.phase = Phase::Running;
            }
            ProgressEvent::Session { session_id } => self.session = Some(session_id),
            ProgressEvent::Step(s) => {
                let time = s.mac_s.zip(s.sending_s).zip(s.script_s);
                self.points.push(Point {
                    step: s.step,
                    loss: s.loss,
                    tokens: s.tokens,
                    elapsed: s.elapsed_s,
                    examples: s.examples,
                    lr: s.lr,
                    time: time.map(|((mac, sending), script)| StepTime {
                        writing: s.writing_s.unwrap_or_default(),
                        mac,
                        sending,
                        script,
                    }),
                });
                if self.phase == Phase::Starting {
                    self.phase = Phase::Running;
                }
            }
            ProgressEvent::Wrote(wrote) => {
                self.wrote.pop_if(|last| last.step == wrote.step);
                self.wrote.push(wrote);
            }
            ProgressEvent::Trained(trained) => {
                self.trained.push(trained);
                let too_many = self.trained.len().saturating_sub(TRAINED_KEPT);
                self.trained.drain(..too_many);
            }
            ProgressEvent::HeldOut { step, loss } => self.held_out.push((step, loss)),
            ProgressEvent::Numbers { step, numbers } => {
                for (name, value) in numbers {
                    self.own_numbers.entry(name).or_default().push((step, value));
                }
            }
            ProgressEvent::Checkpoint { step, path, kind, time } => {
                self.saved.push(Saved { step, path, kind, time });
                if !self.checkpoints.contains(&step) {
                    self.checkpoints.push(step);
                }
            }
            ProgressEvent::Resumed { from_step } => {
                // The steps after the checkpoint run again; only the new run counts. (It resumes
                // from the latest checkpoint, so no checkpoint needs removing.)
                self.points.retain(|p| p.step <= from_step);
                self.held_out.retain(|(step, _)| *step <= from_step);
                self.own_numbers.values_mut().for_each(|of| of.retain(|(step, _)| *step <= from_step));
                self.wrote.retain(|wrote| wrote.step <= from_step);
                self.trained.retain(|trained| trained.step <= from_step);
                self.resumed_from = Some(from_step);
                self.waiting = None;
                self.pace_from = self.points.len();
            }
            ProgressEvent::Waiting { reason, why } => {
                match reason.as_str() {
                    "moving" => self.lost_its_mac = true,
                    "lent" => self.lost_its_mac = false,
                    _ => {} // `no_mac` may follow either
                }
                (self.waiting, self.why_waiting) = (Some(reason), why);
            }
            ProgressEvent::Moved { step, again, host } => {
                let other_chip = self.host.as_ref().is_some_and(|before| before.chip != host.chip);
                if std::mem::take(&mut self.lost_its_mac) {
                    self.moves.push(Move { step, again, host: host.clone(), other_chip });
                }
                (self.host, self.waiting, self.cant_move) = (Some(host), None, false);
                self.pace_from = self.points.len();
            }
            ProgressEvent::CantMove {} => self.cant_move = true,
            ProgressEvent::Adapter { dir, bytes, seconds } => {
                self.waiting = None;
                self.arrived = bytes.zip(seconds);
                self.adapter_dir = Some(dir);
            }
            ProgressEvent::Compare(c) => self.compares.push(c),
            ProgressEvent::Done(d) => {
                self.done = Some(d);
                self.phase = Phase::Done;
            }
            ProgressEvent::Error { code, message } => self.phase = Phase::Failed { code, message },
            ProgressEvent::Cancelled { .. } => self.phase = Phase::Cancelled,
        }
    }

    /// A past job, from its `progress.jsonl`. Lines that don't parse are skipped.
    pub fn replay(folder: &Path) -> Option<Self> {
        let text = fs::read(folder.join("progress.jsonl")).ok()?;
        let mut job = Self::new(folder.file_name()?.to_string_lossy());
        for event in String::from_utf8_lossy(&text).lines().filter_map(ProgressEvent::parse) {
            job.apply(event);
        }
        if job.phase.is_running() {
            job.phase = Phase::Stopped;
        }
        Some(job)
    }
}

/// How far it is, at a glance.
#[derive(Clone, Debug, Default, PartialEq)]
pub struct Glance {
    pub step: u32,
    /// The latest.
    pub loss: Option<f64>,
    /// The loss so far, or the reward if there's one, in at most 40 points.
    pub curve: Vec<f64>,
    pub reward: Option<f64>,
}

#[derive(Clone, Debug, PartialEq)]
pub struct JobSummary {
    pub id: String,
    pub created_at: OffsetDateTime,
    pub host_name: String,
    pub host_id: Option<String>,
    pub base_model: String,
    pub dataset_name: String,
    pub status: &'static str,
    pub final_loss: Option<f64>,
    /// Done, but Finish wasn't pressed: its data is still on the host, which stays busy with it
    /// until 30 idle minutes have passed.
    pub data_on_host: bool,
    /// A run from code, whose saved states are still on the host. It doesn't keep the host busy.
    pub saved_states: bool,
    /// It failed or was cut off, so nobody closed this session: the host is as busy with it, for
    /// nothing. `App` closes it once the host can be reached.
    pub left_session: Option<String>,
    pub is_code: bool,
    pub name: Option<String>,
    pub glance: Glance,
    /// Why it isn't training now, while it runs.
    pub waiting: Option<String>,
}

#[derive(Clone, Debug, PartialEq)]
pub enum Finished {
    Deleted,
    /// The host had forgotten it: closed before, or its 24-hour cleanup.
    AlreadyGone,
    Failed(String),
}

#[derive(Clone)]
pub struct Jobs(Arc<Inner>);

struct Inner {
    helpers: Helpers,
    jobs_dir: PathBuf,
    changed: Changed,
    state: Mutex<State>,
    /// Held while the list is read and replaced, so an older reading can't replace a newer one.
    reading: Mutex<()>,
}

#[derive(Default)]
struct State {
    /// Runs from code, by ID: each with a Mac, waiting for one, or with its result on the way here.
    code: BTreeMap<String, Job>,
    past: Vec<JobSummary>,
    /// Runs that ended while PostLab was open, as they ended.
    ended: HashMap<String, Job>,
    /// The details read so far, so an open job can still be finished if its folder is moved
    /// (Show in Finder, then a drag to the Desktop, moves it).
    known: HashMap<String, JobMeta>,
}

/// A host deletes a job's data by itself after 24 hours (SPEC-engine).
pub(crate) const HOST_KEEPS_FOR: time::Duration = time::Duration::hours(24);

impl Jobs {
    pub fn new(helpers: Helpers, jobs_dir: PathBuf, changed: Changed) -> Self {
        let jobs =
            Self(Arc::new(Inner { helpers, jobs_dir, changed, state: Mutex::default(), reading: Mutex::default() }));
        jobs.reload();
        jobs
    }

    pub fn running_count(&self) -> usize {
        self.0.state.locked().code.len()
    }

    /// The newest one that's running.
    pub fn current(&self) -> Option<Job> {
        self.0.state.locked().code.values().next_back().cloned()
    }

    pub fn running(&self) -> Vec<Job> {
        self.0.state.locked().code.values().cloned().collect()
    }

    // Runs from code. The gateway writes their folders.

    /// It started, or has a Mac now. True the first time.
    pub fn run_changed(&self, id: &str) -> bool {
        let new = {
            let mut state = self.0.state.locked();
            let new = !state.code.contains_key(id);
            state.code.entry(id.into()).or_insert_with(|| {
                // The gateway opened it again: it keeps its folder, and its steps so far.
                let before = self.folder(id).and_then(|folder| Job::replay(&folder));
                Job { phase: Phase::Starting, ..before.unwrap_or_else(|| Job::new(id)) }
            });
            new
        };
        self.reload();
        new
    }

    pub fn run_event(&self, id: &str, event: ProgressEvent) {
        let over = {
            let mut state = self.0.state.locked();
            let Some(job) = state.code.get_mut(id) else { return };
            job.apply(event);
            let over = !job.phase.is_running();
            if over && let Some(job) = state.code.remove(id) {
                state.ended.insert(id.into(), job);
            }
            over
        };
        if over { self.reload() } else { (self.0.changed)() }
    }

    /// The gateway has stopped, and nobody follows them any more.
    pub fn runs_gone(&self) {
        let gone = std::mem::take(&mut self.0.state.locked().code);
        if !gone.is_empty() {
            self.reload(); // read back from their folders: stopped
        }
    }

    /// Every job, running ones first and as they are now, then the newest.
    pub fn past(&self) -> Vec<JobSummary> {
        let state = self.0.state.locked();
        let mut past = state.past.clone();
        for job in state.code.values() {
            if let Some(summary) = past.iter_mut().find(|summary| summary.id == job.id) {
                summary.glance = job.glance();
                summary.waiting = job.waiting.clone().filter(|_| job.is_waiting());
            }
        }
        past
    }

    /// The running job, or a past one.
    pub fn job(&self, id: &str) -> Option<Job> {
        {
            let state = self.0.state.locked();
            if let Some(job) = state.code.get(id).or_else(|| state.ended.get(id)) {
                return Some(job.clone());
            }
        }
        Job::replay(&self.folder(id)?)
    }

    /// None for anything that isn't a plain folder name, so an ID can't lead anywhere else.
    pub fn folder(&self, id: &str) -> Option<PathBuf> {
        let plain = !id.is_empty() && !id.starts_with('.') && !id.contains(['/', '\\']);
        plain.then(|| self.0.jobs_dir.join(id))
    }

    /// Stop was pressed. Only the gateway can do it, so this says that it's on its way.
    pub fn stopping(&self, id: &str) {
        if let Some(job) = self.0.state.locked().code.get_mut(id) {
            job.cancelling = true;
        }
        (self.0.changed)();
    }

    /// Reads the list again from the job folders.
    pub fn reload(&self) {
        {
            let _reading = self.0.reading.locked();
            let past = self.list(&self.running());
            self.0.state.locked().past = past;
        }
        (self.0.changed)();
    }

    /// The caller holds `reading`.
    fn list(&self, running: &[Job]) -> Vec<JobSummary> {
        let names: Vec<String> = fs::read_dir(&self.0.jobs_dir)
            .into_iter()
            .flatten()
            .flatten()
            .filter_map(|entry| entry.file_name().into_string().ok())
            .filter(|name| !name.starts_with('.'))
            .collect();
        let mut past: Vec<_> = names.iter().filter_map(|id| self.summary(id, running)).collect();
        past.sort_by_key(|job| (job.status != "Running", std::cmp::Reverse(job.created_at)));
        past
    }

    fn summary(&self, id: &str, running: &[Job]) -> Option<JobSummary> {
        let folder = self.0.jobs_dir.join(id);
        let running = running.iter().find(|job| job.id == id);
        // A job that has just started has no progress.jsonl yet, but it's listed. One that crashed
        // that early is too, for as long as we remember why.
        let job = Job::replay(&folder)
            .or_else(|| running.cloned())
            .or_else(|| self.0.state.locked().ended.get(id).cloned())?;
        let glance = job.glance();
        let meta = JobMeta::read(&folder);
        let created = || fs::metadata(&folder).and_then(|m| m.created()).ok().map(OffsetDateTime::from);
        let created_at = meta.as_ref().map(|m| m.created_at).or_else(created).unwrap_or(OffsetDateTime::UNIX_EPOCH);
        let session = job.done.as_ref().and_then(|d| d.session_id.as_ref());
        let may_be_there = meta.as_ref().is_some_and(|m| m.host_id.is_some() && m.finished_at.is_none())
            && created_at > OffsetDateTime::now_utc() - HOST_KEEPS_FOR;
        let is_code = meta.as_ref().is_some_and(JobMeta::is_code);
        let freed = meta.as_ref().is_some_and(|m| m.freed_at.is_some());
        let cut_off = running.is_none() && matches!(job.phase, Phase::Stopped | Phase::Failed { .. });
        Some(JobSummary {
            id: id.into(),
            created_at,
            host_name: meta
                .as_ref()
                .map(|m| m.host_name.clone())
                .or_else(|| job.host.as_ref().map(|h| h.chip.clone()))
                .unwrap_or_else(|| "?".into()),
            host_id: meta.as_ref().and_then(|m| m.host_id.clone()),
            base_model: meta.as_ref().map_or_else(|| "?".into(), |m| m.base_model.clone()),
            dataset_name: meta.as_ref().map_or_else(|| "?".into(), |m| m.dataset_name.clone()),
            status: if running.is_some() { "Running" } else { job.phase.word() },
            final_loss: job.done.as_ref().and_then(|d| d.final_loss),
            // A run from code frees its Mac at the end, whatever is still there.
            data_on_host: job.phase == Phase::Done && session.is_some() && may_be_there && !is_code,
            saved_states: is_code && may_be_there && job.session.is_some(),
            left_session: job.session.filter(|_| cut_off && may_be_there && !freed),
            is_code,
            name: meta.as_ref().and_then(|m| m.name.clone()),
            glance,
            waiting: job.waiting.filter(|_| running.is_some()),
        })
    }

    /// One of our jobs is there: running, or over but not closed.
    pub fn uses(&self, host_id: &str) -> bool {
        let there = |job: &JobSummary| job.host_id.as_deref() == Some(host_id);
        self.past()
            .iter()
            .filter(|job| there(job))
            .any(|job| job.data_on_host || job.saved_states || job.left_session.is_some() || job.status == "Running")
    }

    /// Our latest done but unfinished job there: likely why a busy host is busy.
    pub fn unfinished_job(&self, host_id: &str) -> Option<JobSummary> {
        self.past().into_iter().find(|job| job.data_on_host && job.host_id.as_deref() == Some(host_id))
    }

    /// Copies the adapter folder to `target`. An earlier copy there is replaced (the save panel
    /// asked), but nothing else ever is: replacing deletes the folder and everything in it.
    pub fn save_adapter(&self, id: &str, target: &Path) -> io::Result<()> {
        let source = self.folder(id).ok_or(io::ErrorKind::InvalidInput)?.join("adapter");
        let names = |dir: &Path| -> io::Result<HashSet<OsString>> {
            fs::read_dir(dir)?.map(|entry| Ok(entry?.file_name())).collect()
        };
        let mut ours = names(&source)?;
        ours.insert(".DS_Store".into()); // Finder adds it to a folder it showed
        let there = target.symlink_metadata().is_ok();
        if there && !names(target).is_ok_and(|there| there.is_subset(&ours)) {
            let name = target.file_name().unwrap_or_default().to_string_lossy();
            return Err(io::Error::other(format!("“{name}” has other things in it. Choose another name.")));
        }
        // Copied next to it first, so a failed copy leaves the old one alone.
        let folder = target.parent().ok_or(io::ErrorKind::InvalidInput)?;
        let (fresh, old) = (folder.join(format!(".{}", keyfile::uuid())), folder.join(format!(".{}", keyfile::uuid())));
        copy_dir(&source, &fresh)
            .and_then(|()| if there { fs::rename(target, &old) } else { Ok(()) })
            .and_then(|()| {
                fs::rename(&fresh, target).inspect_err(|_| {
                    let _ = fs::rename(&old, target);
                })
            })
            .inspect_err(|_| {
                let _ = fs::remove_dir_all(&fresh);
            })?;
        if there { fs::remove_dir_all(&old) } else { Ok(()) }
    }

    /// Try it for a finished job.
    pub fn try_it(&self, target: TryItTarget, changed: Changed) -> TryIt {
        TryIt::new(self.0.helpers.clone(), target, changed)
    }

    pub fn meta(&self, id: &str) -> Option<JobMeta> {
        let read = self.folder(id).and_then(|folder| JobMeta::read(&folder));
        let mut state = self.0.state.locked();
        if let Some(meta) = read {
            state.known.insert(id.into(), meta);
        }
        state.known.get(id).cloned()
    }

    /// `postlab.app.finish` deletes the job's session and files on the host, and `job.json`
    /// remembers that it's done.
    pub fn finish(&self, id: &str, target: &TryItTarget) -> Finished {
        self.close(id, &target.host, &target.session_id, false)
    }

    /// The host is free of a job that was cut off. What a script saved stays, to start again from.
    pub fn free(&self, job: &JobSummary, host: &HostConnection, session_id: &str) -> Finished {
        self.close(&job.id, host, session_id, job.is_code)
    }

    fn close(&self, id: &str, host: &HostConnection, session_id: &str, keep_saved: bool) -> Finished {
        #[derive(Deserialize)]
        struct Reply {
            deleted: Option<bool>,
            error: Option<Problem>,
        }
        #[derive(Deserialize)]
        struct Problem {
            code: String,
            message: String,
        }
        let helpers = &self.0.helpers;
        let (mut args, key_file) = match host_args(helpers, host) {
            Ok(made) => made,
            Err(e) => return Finished::Failed(format!("Couldn't write the key file: {e}")),
        };
        args.extend(args!["--session", session_id]);
        if keep_saved {
            args.push("--keep-saved".into());
        }
        let mut command = (helpers.command)("postlab.app.finish", args);
        command.delete_after_exit.push(key_file);
        let (mut deleted, mut failure) = (None, None);
        let ended = helpers.runner.start(command).and_then(|mut child| {
            for reply in child.by_ref().filter_map(|line| serde_json::from_str::<Reply>(&line).ok()) {
                failure = reply.error.map(|e| error_text(&e.code, &e.message)).or(failure.take());
                deleted = reply.deleted.or(deleted);
            }
            child.finish()
        });
        if let Some(why) = failure.or_else(|| ended.err().map(|e| e.reason())) {
            return Finished::Failed(why);
        }
        let Some(deleted) = deleted else { return Finished::Failed("Finish ended without an answer.".into()) };
        if let Some(mut meta) = self.meta(id) {
            *(if keep_saved { &mut meta.freed_at } else { &mut meta.finished_at }) = Some(whole_second());
            // Only where the job still is: writing would make its folder again.
            if let Some(folder) = self.folder(id).filter(|f| f.is_dir()) {
                let _ = meta.write(&folder);
            }
            self.0.state.locked().known.insert(id.into(), meta);
        }
        self.reload();
        if deleted { Finished::Deleted } else { Finished::AlreadyGone }
    }

    /// Removes a past job's folder, and never anything else.
    pub fn delete(&self, id: &str) -> io::Result<()> {
        let folder = self
            .folder(id)
            .filter(|folder| self.running().iter().all(|job| job.id != id) && folder.is_dir())
            .filter(|folder| folder.join("progress.jsonl").exists() || JobMeta::read(folder).is_some())
            .ok_or_else(|| io::Error::other("That isn't a finished job."))?;
        fs::remove_dir_all(folder)?;
        {
            let mut state = self.0.state.locked();
            state.known.remove(id);
            state.ended.remove(id);
        }
        self.reload();
        Ok(())
    }
}

/// `--host` and `--key-file` for what the app starts, and the key file to delete afterwards.
pub(crate) fn host_args(helpers: &Helpers, host: &HostConnection) -> io::Result<(Vec<String>, PathBuf)> {
    let key_file = keyfile::write(&host.key, &helpers.run_dir)?;
    Ok((args!["--host", host.base_url(), "--key-file", key_file.display()], key_file))
}

fn copy_dir(from: &Path, to: &Path) -> io::Result<()> {
    fs::create_dir(to)?;
    for entry in fs::read_dir(from)? {
        let entry = entry?;
        let target = to.join(entry.file_name());
        if entry.file_type()?.is_dir() {
            copy_dir(&entry.path(), &target)?;
        } else {
            fs::copy(entry.path(), target)?;
        }
    }
    Ok(())
}
