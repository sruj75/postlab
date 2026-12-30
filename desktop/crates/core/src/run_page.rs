//! What a job's page shows beyond the curve: every number it has, where the time went, what it
//! saved, and whether it can carry on (SPEC-dashboard).

use std::collections::BTreeMap;
use std::path::{Path, PathBuf};

use serde::Deserialize;
use time::{Duration, OffsetDateTime};

use crate::events::{MacTrained, MacWrote, Trained, Wrote};
use crate::jobs::{Job, JobMeta, Move, Phase, Point, Saved, StepTime};
use crate::process::Command;
use crate::view::{
    AnswersView, MoveView, NumberView, QuestionView, RewardsView, SavedView, TeamMacView, TeamView, TimeStep, TimeView,
    Tone, WriterView, WritingView,
};

/// Each is a small chart, and a page has a dozen.
const MOST_POINTS: usize = 240;
/// As many bars as are easy to tell apart. The shares are theirs too: how it goes now.
const BARS: usize = 60;
const KEPT_FOR: Duration = Duration::hours(24);

/// Every nth, and always the last.
pub fn thinned<T>(points: Vec<T>, most: usize) -> Vec<T> {
    let every = points.len().div_ceil(most).max(1);
    let last = points.len().saturating_sub(1);
    points.into_iter().enumerate().filter(|(i, _)| i % every == 0 || *i == last).map(|(_, point)| point).collect()
}

/// The ones PostLab counts, by names the page knows, then the script's own.
pub fn numbers(job: &Job) -> Vec<NumberView> {
    let before = std::iter::once(None).chain(job.points.iter().map(Some));
    // A step's length is in its parts. Without them it's the time since the last one.
    let seconds = |before: Option<&Point>, now: &Point| {
        now.time.map(|t| t.writing + t.mac + t.sending + t.script).or_else(|| Some(now.elapsed - before?.elapsed))
    };
    let steps: Vec<_> = before.zip(&job.points).map(|(before, now)| (now, seconds(before, now))).collect();
    let steps = thinned(steps, MOST_POINTS); // the same ones for each, so they make one table
    let each = |name: &str, of: &dyn Fn(&Point, Option<f64>) -> Option<f64>| {
        let points = steps.iter().filter_map(|(point, seconds)| Some((point.step, of(point, *seconds)?)));
        NumberView { name: name.into(), points: points.filter(|(_, value)| value.is_finite()).collect() }
    };
    let counted = [
        each("loss", &|point, _| point.loss),
        each("lr", &|point, _| Some(point.lr)),
        each("tokens", &|point, _| Some(point.tokens as f64)),
        each("examples", &|point, _| Some(f64::from(point.examples?))),
        each("secondsPerStep", &|_, seconds| seconds),
        each("tokensPerSecond", &|point, seconds| {
            let took = point.time.map_or(seconds?, |time| time.mac);
            (took > 0.0).then(|| point.tokens as f64 / took)
        }),
    ];
    let wrote =
        thinned(job.wrote.iter().filter(|w| w.answers > 0 && w.step <= job.current_step()).collect(), MOST_POINTS);
    let written = |name: &str, of: fn(&Wrote) -> f64| NumberView {
        name: name.into(),
        points: wrote.iter().map(|w| (w.step, of(w))).collect(),
    };
    let written = [
        written("answers", |w| f64::from(w.answers)),
        written("answerLength", |w| w.tokens as f64 / f64::from(w.answers)),
        written("endedThemselves", |w| f64::from(w.ended) / f64::from(w.answers)),
        written("writtenPerSecond", |w| w.macs.iter().map(per_second).sum()),
    ];
    let own = job
        .own_numbers
        .iter()
        .map(|(name, points)| NumberView { name: name.clone(), points: thinned(points.clone(), MOST_POINTS) });
    counted.into_iter().chain(written).chain(own).filter(|number| !number.points.is_empty()).collect()
}

fn per_second(mac: &MacWrote) -> f64 {
    if mac.seconds > 0.0 { mac.tokens as f64 / mac.seconds } else { 0.0 }
}

/// Who writes the answers it learns from, for the newest step that has some.
pub fn writing(job: &Job) -> Option<WritingView> {
    // What's written for a last check, after the last step, isn't for a step.
    let of_a_step = |w: &&Wrote| w.answers > 0 && (job.phase.is_running() || w.step <= job.current_step());
    let wrote = job.wrote.iter().rev().find(of_a_step)?;
    let mut macs: Vec<_> = wrote.macs.iter().collect();
    macs.sort_by_key(|mac| std::cmp::Reverse(mac.answers));
    let macs = macs.into_iter().map(|mac| WriterView {
        name: mac.name.clone(),
        answers: mac.answers,
        tokens_per_second: per_second(mac),
        weights_seconds: mac.weights_s,
    });
    Some(WritingView {
        step: wrote.step,
        answers: wrote.answers,
        length: wrote.tokens as f64 / f64::from(wrote.answers),
        ended: (100.0 * f64::from(wrote.ended) / f64::from(wrote.answers)).round() as u32,
        macs: macs.collect(),
    })
}

/// The Macs that trained the newest step, if they were several.
pub fn team(job: &Job) -> Option<TeamView> {
    let newest = job.trained.last().filter(|trained| trained.macs.len() > 1)?;
    let names = |trained: &Trained| trained.macs.iter().map(|mac| mac.name.clone()).collect::<Vec<_>>();
    let macs = newest.macs.iter().map(|mac| TeamMacView {
        name: mac.name.clone(),
        share: (100.0 * mac.share).round() as u32,
        layers: mac.layers.zip(newest.of_layers).map(|((from, to), of)| format!("{} to {to} of {of}", from + 1)),
        memory_gb: mac.gb,
        seconds: mac.seconds,
        bytes_per_second: mac.bytes_per_s,
    });
    let same: Vec<_> = job.trained.iter().rev().take_while(|trained| names(trained) == names(newest)).collect();
    let sum = |of: fn(&Trained) -> Option<f64>| same.iter().filter_map(|trained| of(trained)).sum::<f64>();
    let gained = gain(&newest.macs[0].name, sum(|t| t.alone_s) / sum(|t| t.seconds), same.len());
    let whole =
        newest.macs.iter().any(|mac| mac.layers.is_none_or(|(from, to)| from == 0 && Some(to) == newest.of_layers));
    let text = match newest.of_layers {
        None => gained,
        Some(_) if whole => format!("{gained} Some have only a part of the model's layers."),
        Some(_) => format!("{}{}", needs(newest), waits(newest)),
    };
    let notes = newest.of_layers.map(|_| sees(newest)).into_iter().chain(newest.why.clone()).collect();
    Some(TeamView { text, notes, macs: macs.collect() })
}

fn gain(first: &str, times: f64, steps: usize) -> String {
    let over = if steps == 1 { "in the latest step".into() } else { format!("over the latest {steps} steps") };
    match times {
        t if !t.is_finite() || t <= 0.0 => "They share the examples of each step.".into(),
        t if t >= 1.05 => format!("{t:.1}× as fast as {first} alone, measured {over}."),
        t if t > 0.95 => format!("As fast as {first} alone, measured {over}."),
        t => format!("{t:.1}× as fast as {first} alone, measured {over}. Macs that keep slowing it down are let go."),
    }
}

/// Why so many have a part of the model each.
fn needs(trained: &Trained) -> String {
    let (all, few) = (trained.macs.len(), trained.few.unwrap_or(0));
    let saves = trained.few_s.zip(trained.planned_s).map_or(0.0, |(few, all)| 100.0 * (1.0 - all / few));
    match all.checked_sub(few) {
        _ if few < 2 => "Each of these Macs has a part of the model's layers.".into(),
        Some(0) => format!("It takes these {all} Macs to hold the model. Each has a part of its layers."),
        Some(more) if saves >= 1.0 => {
            let others = if more == 1 { "one makes".into() } else { format!("{more} make") };
            format!("{all} Macs. {few} could just hold the model, and the other {others} a step {saves:.0}% shorter.")
        }
        _ => "Each of these Macs has a part of the model's layers.".into(),
    }
}

fn waits(trained: &Trained) -> String {
    let mut busy: Vec<_> = trained.macs.iter().filter_map(|mac| Some((mac.seconds?, &mac.name))).collect();
    busy.sort_by(|a, b| b.0.total_cmp(&a.0));
    match busy[..] {
        [(most, name), (next, _), ..] if most > 1.2 * next => format!(" The others wait for {name} most."),
        _ => String::new(),
    }
}

/// Who sees what when some have only a part of the layers.
fn sees(trained: &Trained) -> String {
    let ends = |mac: &&MacTrained| mac.layers.is_some_and(|(from, to)| from == 0 || Some(to) == trained.of_layers);
    let (sees, between): (Vec<_>, Vec<_>) = trained.macs.iter().partition(ends);
    let named = |macs: Vec<&MacTrained>| list(&macs.iter().map(|mac| mac.name.as_str()).collect::<Vec<_>>());
    let has = if sees.len() == 1 { "has" } else { "have" };
    let mut note = format!("Your examples are seen by {}, which {has} the first or the last layers.", named(sees));
    if !between.is_empty() {
        let gets = if between.len() == 1 { "gets" } else { "get" };
        note += &format!(
            " {}, in between, {gets} numbers from which a determined owner could guess at them.",
            named(between)
        );
    }
    note
}

/// "A", "A and B", "A, B and C".
fn list(names: &[&str]) -> String {
    match names {
        [] => String::new(),
        [one] => (*one).into(),
        [all @ .., last] => format!("{} and {last}", all.join(", ")),
    }
}

/// None if its script says none.
pub fn rewards(job: &Job) -> Option<RewardsView> {
    let of = |name: &str| job.own_numbers.get(name).map(|points| thinned(points.clone(), MOST_POINTS));
    Some(RewardsView { points: of("reward")?, held_out: of("eval/reward").unwrap_or_default() })
}

#[derive(Deserialize)]
struct Shown {
    step: u32,
    questions: Vec<QuestionView>,
    left_out: u32,
}

/// Some of the answers of one step, as `gateway/shown.py` keeps them, or of the newest there are.
pub fn answers(folder: &Path, step: Option<u32>) -> AnswersView {
    let text = std::fs::read_to_string(folder.join("answers.jsonl")).unwrap_or_default();
    let mut found: BTreeMap<u32, Vec<Shown>> = BTreeMap::new();
    let mut before = 0;
    for one in text.lines().filter_map(|line| serde_json::from_str::<Shown>(line).ok()) {
        if one.step < before {
            found.split_off(&one.step); // it carried on from an earlier step
        }
        before = one.step;
        found.entry(one.step).or_default().push(one);
    }
    let steps: Vec<u32> = found.keys().copied().collect();
    let step = step.filter(|step| found.contains_key(step)).or(steps.last().copied()).unwrap_or_default();
    let mut view = AnswersView { steps, step, left_out: 0, questions: Vec::new() };
    for part in found.remove(&step).unwrap_or_default() {
        view.left_out += part.left_out;
        for question in part.questions {
            match view.questions.iter_mut().find(|other| other.question == question.question) {
                Some(same) => same.answers.extend(question.answers),
                None => view.questions.push(question),
            }
        }
    }
    for question in &mut view.questions {
        question.answers.sort_by(|a, b| b.strength.total_cmp(&a.strength));
    }
    view
}

/// None if the Mac doesn't say how long it computed.
pub fn time(job: &Job) -> Option<TimeView> {
    let known = |point: &Point| {
        let time = point.time?;
        let StepTime { writing, mac, sending, script } = time;
        Some(TimeStep { step: point.step, writing, mac, sending, script })
    };
    let mut steps: Vec<_> = job.points.iter().rev().map_while(known).take(BARS).collect();
    steps.reverse();
    let sum = |of: fn(&TimeStep) -> f64| steps.iter().map(of).sum::<f64>();
    let parts = [sum(|t| t.writing), sum(|t| t.mac), sum(|t| t.sending), sum(|t| t.script)];
    let whole: f64 = parts.iter().sum();
    if whole <= 0.0 {
        return None;
    }
    let [writing, mac, sending, script] = parts.map(|part| (100.0 * part / whole).round() as u32);
    let most = writing.max(mac).max(sending).max(script);
    let now = job.trained.last();
    let several = now.is_some_and(|trained| trained.macs.len() > 1);
    let why = now.and_then(|trained| trained.why.as_deref());
    let (what, so) = match most {
        _ if most == writing => ("writing answers", "Every other Mac that's idle and has the memory helps with that."),
        _ if most == mac && several => ("training on the Macs", "Faster ones, or more of them, would help most."),
        _ if most == mac => ("training on the Mac", why.unwrap_or("A faster Mac would help most.")),
        _ if most == script => {
            ("waiting for your script", "What it does between the calls is what slows this run down.")
        }
        _ if several => ("passing results from Mac to Mac", "Their connections are what slows this run down."),
        _ => ("sending", "The connection is what slows this run down."),
    };
    let share = if most > 50 { "Most" } else { "The biggest part" };
    Some(TimeView { text: format!("{share} of each step is {what}. {so}"), writing, mac, sending, script, steps })
}

/// The newest first. One that was saved again under its name is there once.
///
/// `folder`: the run's own. A state in it is on this Mac, and stays.
pub fn saved(job: &Job, folder: Option<&Path>) -> Vec<SavedView> {
    let is_here = |path: &str| {
        let name = path.split_once("://").map_or(path, |(_, rest)| rest).replace([':', '/'], "-");
        folder.is_some_and(|folder| folder.join("states").join(name).is_dir())
    };
    let mut found: Vec<SavedView> = Vec::new();
    for Saved { step, path, kind, time } in job.saved.iter().rev() {
        let path = path.replacen("tinker://", "postlab://", 1); // both work in a script
        if found.iter().all(|other| other.path != path) {
            found.push(SavedView {
                name: path.rsplit('/').next().unwrap_or_default().into(),
                step: *step,
                to_ask: kind.as_deref() == Some("sampler_weights"),
                here: is_here(&path),
                // The Mac counts from when the run last used it, so never earlier than this.
                kept_until: time.map(|time| (time + KEPT_FOR).unix_timestamp() as f64 * 1000.0),
                path,
            });
        }
    }
    found
}

/// Why a run from code isn't training now.
pub fn waiting(reason: &str) -> (&'static str, Tone) {
    match reason {
        "no_mac" => ("Waiting for a Mac", Tone::Warn),
        "own_mac" => ("Needs your Mac too", Tone::Warn),
        "moving" => ("Moving to another Mac", Tone::Warn),
        "lent" => ("Its script uses another run", Tone::Plain),
        _ => ("No connection", Tone::Warn),
    }
}

/// Where it went on at another Mac, and what that means for its numbers.
pub fn moves(job: &Job) -> Vec<MoveView> {
    let words = |m: &Move| {
        let again = match m.again {
            0 => String::new(),
            1 => ", 1 step done again".into(),
            n => format!(", {n} steps done again"),
        };
        let chip = if m.other_chip { " Tiny rounding differences are normal between chips." } else { "" };
        format!("Moved to {} at step {}{again}.{chip}", m.host.chip, m.step)
    };
    job.moves.iter().map(|m| MoveView { step: m.step, text: words(m) }).collect()
}

/// What to know about a run from code while it goes on.
pub fn notes(job: &Job, host_name: &str) -> Vec<String> {
    let mut notes: Vec<_> = moves(job).into_iter().map(|m| m.text).collect();
    if !job.phase.is_running() {
        return notes;
    }
    let why = job.why_waiting.clone().unwrap_or_default();
    match job.waiting.as_deref() {
        Some("no_mac") => notes.push(format!("{why} This starts by itself once one is free. Keep PostLab open.")),
        Some("moving") => notes.push(format!("{why} This goes on at another Mac, from where it was.")),
        Some("lent" | "own_mac") => notes.push(why),
        Some(_) => notes.push(format!(
            "Can't reach {host_name} right now. If it isn't back in 2 minutes, this goes on at another Mac."
        )),
        None => {}
    }
    if job.cant_move {
        notes.push(format!(
            "Can't move: slow connection. If {host_name} leaves, another Mac has to do this run's steps again."
        ));
    }
    notes
}

/// A run from code, in its own words. `asks`: nothing is trained, a script or a chat only asks a model.
pub fn status(job: &Job, asks: bool) -> (&'static str, Tone) {
    match &job.phase {
        _ if job.cancelling && job.phase.is_running() => ("Stopping…", Tone::Plain),
        Phase::Starting | Phase::Running if job.is_waiting() => waiting(job.waiting.as_deref().unwrap_or_default()),
        Phase::Starting | Phase::Running if job.downloaded().is_some() => ("Downloading", Tone::Good),
        Phase::Starting | Phase::Running if asks => ("Answering", Tone::Good),
        Phase::Starting | Phase::Running if job.points.is_empty() && job.wrote.is_empty() => {
            ("Waiting for its first step", Tone::Plain)
        }
        Phase::Starting | Phase::Running => ("Training", Tone::Good),
        Phase::Done => ("Done", Tone::Good),
        Phase::Cancelled => ("Stopped by you", Tone::Plain),
        Phase::Stopped => ("Cut off", Tone::Warn),
        Phase::Failed { code, .. } => match code.as_str() {
            "stopped_by_host" => ("Stopped by the host", Tone::Warn),
            "on_battery" | "low_battery" | "not_available" | "unavailable" | "session_not_found" | "cut_off" => {
                ("Cut off", Tone::Warn)
            }
            _ => ("Failed", Tone::Bad),
        },
    }
}

/// A recipe's run, as `postlab.training.run` keeps it.
pub struct Recipe {
    id: String,
    python: PathBuf,
    state: Option<State>,
}

#[derive(Deserialize)]
struct RunFile {
    state: Option<State>,
}

#[derive(Deserialize)]
struct State {
    step: u32,
    /// Seconds since 1970.
    time: f64,
}

impl Recipe {
    /// None for a script's own run: only the script can go on with it.
    pub fn of(meta: &JobMeta, runs: &Path) -> Option<Self> {
        let id = meta.recipe_run()?;
        let folder = runs.join(id);
        let run: RunFile = serde_json::from_slice(&std::fs::read(folder.join("run.json")).ok()?).ok()?;
        let python = PathBuf::from(std::fs::read_to_string(folder.join("python")).ok()?);
        Some(Self { id: id.into(), python, state: run.state })
    }

    pub fn can_carry_on(&self) -> bool {
        self.python.is_file() && !self.is_too_old()
    }

    fn is_too_old(&self) -> bool {
        let since = |time: f64| OffsetDateTime::now_utc().unix_timestamp() as f64 - time;
        self.state.as_ref().is_some_and(|state| since(state.time) > KEPT_FOR.as_seconds_f64())
    }

    /// What **Continue** will do, or why it isn't there.
    pub fn words(&self) -> String {
        match &self.state {
            _ if self.is_too_old() => {
                "It can't carry on: its saved state is gone. The Mac deletes it after 24 hours.".into()
            }
            _ if !self.python.is_file() => "It can't carry on from here: the Python it ran with is gone.".into(),
            Some(state) => {
                format!("It can carry on from step {}, with everything it had learned until then.", state.step)
            }
            None => "It hadn't saved anything yet, so it would start over.".into(),
        }
    }

    /// The same as the user's `postlab run resume`, in the Python it was started with.
    pub fn carry_on(&self, env: std::collections::BTreeMap<String, String>) -> Command {
        let args = ["-m", "postlab.training.cli", "run", "resume", &self.id];
        Command { program: self.python.clone(), args: args.map(String::from).to_vec(), env, ..Command::default() }
    }
}
