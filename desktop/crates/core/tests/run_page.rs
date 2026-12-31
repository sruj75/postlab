//! What a job's page shows beyond the curve (SPEC-dashboard).

mod common;

use std::fs;

use common::TempDir;
use postlab_core::events::ProgressEvent;
use postlab_core::jobs::{Job, JobMeta, Phase, Trend};
use postlab_core::run_page::{self, Recipe};
use postlab_core::view::AnswersView;

fn job(lines: &[String]) -> Job {
    let mut job = Job::new("j");
    lines.iter().for_each(|line| job.apply(ProgressEvent::parse(line).unwrap_or_else(|| panic!("{line}"))));
    job
}

/// A step's own time is its three parts together.
fn step(step: u32, elapsed: f64, parts: Option<[f64; 3]>) -> String {
    let mut line = serde_json::json!({"event": "step", "step": step, "loss": 2.0, "tokens": 100, "examples": 4, "lr": 1e-4, "elapsed_s": elapsed});
    if let Some([mac, sending, script]) = parts {
        (line["mac_s"], line["sending_s"], line["script_s"]) = (mac.into(), sending.into(), script.into());
    }
    line.to_string()
}

fn number(job: &Job, name: &str) -> Vec<(u32, f64)> {
    run_page::numbers(job).into_iter().find(|n| n.name == name).map(|n| n.points).unwrap_or_default()
}

#[test]
fn every_number_a_run_has() {
    let own = r#"{"event":"numbers","step":2,"numbers":{"eval/better":0.75}}"#;
    let run = job(&[step(1, 9.0, Some([1.0, 0.5, 0.5])), step(2, 13.0, Some([2.0, 1.0, 1.0])), own.into()]);
    assert_eq!(number(&run, "secondsPerStep"), [(1, 2.0), (2, 4.0)]);
    assert_eq!(number(&run, "tokensPerSecond"), [(1, 100.0), (2, 50.0)]); // while the Mac computes
    assert_eq!(number(&run, "eval/better"), [(2, 0.75)]);
    let names: Vec<_> = run_page::numbers(&run).into_iter().map(|n| n.name).collect();
    assert_eq!(names, ["loss", "lr", "tokens", "examples", "secondsPerStep", "tokensPerSecond", "eval/better"]);
    // An older job doesn't say how long its first step took.
    let old = job(&[step(1, 9.0, None), step(2, 13.0, None)]);
    assert_eq!(number(&old, "secondsPerStep"), [(2, 4.0)]);
    assert!(run_page::time(&old).is_none());
}

/// Two Macs wrote half each.
fn wrote(step: u32, answers: u32, ended: u32) -> String {
    let mac = |name: &str, seconds: f64| serde_json::json!({"name": name, "answers": answers / 2, "tokens": answers * 50, "seconds": seconds});
    let mut line = serde_json::json!({"event": "wrote", "step": step, "answers": answers, "tokens": answers * 100, "ended": ended, "macs": [mac("Studio", 2.0), mac("Air", 4.0)]});
    line["macs"][1]["weights_s"] = 3.5.into();
    line.to_string()
}

fn reward(step: u32, reward: f64) -> String {
    serde_json::json!({"event": "numbers", "step": step, "numbers": {"reward": reward}}).to_string()
}

#[test]
fn what_was_written_and_by_whom() {
    let mut run = job(&[step(1, 9.0, None)]);
    assert!(run_page::writing(&run).is_none());
    // While they're written it comes again and again.
    for line in [wrote(2, 4, 1), wrote(2, 8, 6)] {
        run.apply(ProgressEvent::parse(&line).unwrap());
    }
    let now = run_page::writing(&run).unwrap();
    assert_eq!((now.step, now.answers, now.length, now.ended), (2, 8, 100.0, 75));
    let macs: Vec<_> = now.macs.iter().map(|m| (&*m.name, m.answers, m.tokens_per_second, m.weights_seconds)).collect();
    assert_eq!(macs, [("Studio", 4, 200.0, None), ("Air", 4, 100.0, Some(3.5))]);
    assert_eq!(number(&run, "answers"), [], "not before the step is done");
    run.apply(ProgressEvent::parse(&step(2, 19.0, None)).unwrap());
    assert_eq!(number(&run, "answers"), [(2, 8.0)]);
    assert_eq!(number(&run, "answerLength"), [(2, 100.0)]);
    assert_eq!(number(&run, "endedThemselves"), [(2, 0.75)]);
    assert_eq!(number(&run, "writtenPerSecond"), [(2, 300.0)]);
    // For a last look at how good it has become, which no step follows.
    run.apply(ProgressEvent::parse(&wrote(3, 2, 1)).unwrap());
    assert_eq!(run_page::writing(&run).unwrap().step, 3);
    let mut over = run.clone();
    over.phase = Phase::Done;
    assert_eq!(run_page::writing(&over).unwrap().step, 2);
    run.apply(ProgressEvent::parse(r#"{"event":"resumed","from_step":1}"#).unwrap());
    assert!(run_page::writing(&run).is_none());
}

fn trained(step: u32, macs: &[&str], seconds: f64) -> serde_json::Value {
    let share = 1.0 / macs.len() as f64;
    let macs: Vec<_> =
        macs.iter().map(|name| serde_json::json!({"name": name, "share": share, "seconds": 2.0})).collect();
    serde_json::json!({"event": "trained", "step": step, "macs": macs, "seconds": seconds, "alone_s": 8.0})
}

#[test]
fn several_macs_and_what_it_gains() {
    let mut run = job(&[step(1, 9.0, Some([3.0, 0.5, 0.5]))]);
    let mut add = |line: serde_json::Value| {
        run.apply(ProgressEvent::parse(&line.to_string()).unwrap());
        (run_page::team(&run), run_page::time(&run).unwrap().text)
    };
    let why = "Each step is too small to be shared.";
    let (team, time) = add(serde_json::json!({"event": "trained", "step": 1, "why": why}));
    assert!(team.is_none());
    assert_eq!(time, format!("Most of each step is training on the Mac. {why}"));
    let (team, time) = add(trained(2, &["Air", "Studio"], 5.0));
    let team = team.unwrap();
    assert_eq!(team.text, "1.6× as fast as Air alone, measured in the latest step.");
    assert_eq!((team.macs[1].share, team.macs[1].seconds, team.notes.len()), (50, Some(2.0), 0));
    assert!(time.starts_with("Most of each step is training on the Macs."), "{time}");
    // With another Mac it's counted from there.
    add(trained(3, &["Air", "Studio", "Mini"], 4.0));
    let (team, _) = add(trained(4, &["Air", "Studio", "Mini"], 2.4));
    assert_eq!(team.unwrap().text, "2.5× as fast as Air alone, measured over the latest 2 steps.");
    let (team, _) = add(trained(5, &["Air", "Studio"], 16.0));
    assert!(team.unwrap().text.starts_with("0.5× as fast as Air alone, measured in the latest step. Macs that"));
    let (team, _) = add(serde_json::json!({"event": "trained", "step": 6}));
    assert!(team.is_none());
}

#[test]
fn who_sees_what_of_a_split_model() {
    let mut line = trained(1, &["Air", "Mini", "Studio"], 5.0);
    for (i, layers) in [[0, 9], [9, 20], [20, 40]].into_iter().enumerate() {
        line["macs"][i]["layers"] = serde_json::json!(layers);
    }
    line["macs"][1]["seconds"] = 3.0.into();
    line["of_layers"] = 40.into();
    let team = run_page::team(&job(&[line.to_string()])).unwrap();
    assert_eq!(team.text, "Each of these Macs has a part of the model's layers. The others wait for Mini most.");
    assert_eq!(
        team.notes,
        [
            "Your examples are seen by Air and Studio, which have the first or the last layers. Mini, in between, gets numbers from which a determined owner could guess at them."
        ]
    );
    assert_eq!(team.macs[1].layers.as_deref(), Some("10 to 20 of 40"));
    line["few"] = 3.into();
    let team = run_page::team(&job(&[line.to_string()])).unwrap();
    assert!(team.text.starts_with("It takes these 3 Macs to hold the model."), "{}", team.text);
    line["few"] = 2.into();
    line["few_s"] = 8.0.into();
    line["planned_s"] = 4.8.into();
    let team = run_page::team(&job(&[line.to_string()])).unwrap();
    let why = "3 Macs. 2 could just hold the model, and the other one makes a step 40% shorter.";
    assert!(team.text.starts_with(why), "{}", team.text);
    line["macs"][0]["layers"] = serde_json::json!([0, 40]);
    let team = run_page::team(&job(&[line.to_string()])).unwrap();
    assert!(team.text.starts_with("1.6× as fast as Air alone"), "{}", team.text);
    assert!(team.text.ends_with("Some have only a part of the model's layers."));
}

#[test]
fn a_run_that_writes_its_first_answers_is_training() {
    let mut run = job(&[r#"{"event":"started","job_id":"j"}"#.into()]);
    assert_eq!(run_page::status(&run, false).0, "Waiting for its first step");
    assert_eq!(run_page::status(&run, true).0, "Answering");
    run.apply(ProgressEvent::parse(&wrote(1, 4, 1)).unwrap());
    assert_eq!(run_page::status(&run, false).0, "Training");
}

#[test]
fn writing_is_a_part_of_the_time() {
    let mut line: serde_json::Value = serde_json::from_str(&step(1, 9.0, Some([1.0, 0.5, 0.5]))).unwrap();
    line["writing_s"] = 6.0.into();
    let run = job(&[line.to_string()]);
    let time = run_page::time(&run).unwrap();
    assert!(time.text.starts_with("Most of each step is writing answers. "), "{}", time.text);
    assert_eq!((time.writing, time.mac, time.steps[0].writing), (75, 13, 6.0));
    assert_eq!(number(&run, "secondsPerStep"), [(1, 8.0)]);
}

#[test]
fn with_rewards_they_are_what_counts() {
    let run = |rewards: &[f64]| {
        let lines = (1..).zip(rewards).flat_map(|(i, r)| [step(i, f64::from(i), None), reward(i, *r)]);
        job(&lines.collect::<Vec<_>>())
    };
    let ups = [0.1, 0.2, 0.1, 0.2, 0.1, 0.2, 0.3, 0.4, 0.3, 0.5];
    assert_eq!(run(&ups).trend(), Trend::Learning); // the loss stays the same
    let downs: Vec<_> = ups.iter().rev().copied().collect();
    assert_eq!(run(&downs).trend(), Trend::GoingUp);
    assert_eq!(run(&ups.map(|r| r - 1.0)).trend(), Trend::Learning, "rewards can be under 0");
    assert_eq!(run(&[0.5; 12]).trend(), Trend::Flat);
    assert_eq!(run(&[0.0; 12]).trend(), Trend::Flat);
    assert_eq!(run(&ups[..9]).trend(), Trend::TooEarly);
    let mut ran = run(&ups);
    ran.apply(ProgressEvent::parse(r#"{"event":"numbers","step":10,"numbers":{"eval/reward":0.6}}"#).unwrap());
    let shown = run_page::rewards(&ran).unwrap();
    assert_eq!((shown.points.len(), shown.points[9], shown.held_out), (10, (10, 0.5), vec![(10, 0.6)]));
    assert!(run_page::rewards(&job(&[step(1, 1.0, None)])).is_none());
}

#[test]
fn how_a_run_learns_is_called_by_its_name() {
    let with = |loss: Option<&str>| {
        let mut meta = serde_json::json!({"job_id": "j", "source": "code", "base_model": "m", "created_at": "2026-12-29T10:00:00Z"});
        if let Some(loss) = loss {
            meta["loss"] = loss.into();
        }
        serde_json::from_value::<JobMeta>(meta).unwrap().learns_with().map(String::from)
    };
    assert_eq!(with(None), None);
    assert_eq!(with(Some("cross_entropy")), None);
    assert_eq!(with(Some("stable_reinforce")).unwrap(), "PostLab's version of StableReinforce");
    assert_eq!(with(Some("ppo")).unwrap(), "PPO");
}

#[test]
fn some_of_the_answers_of_each_step() {
    let dir = TempDir::new();
    let part = |step: u32, question: &str, answers: &[(&str, f64)], left_out: u32| {
        let answers: Vec<_> =
            answers.iter().map(|(text, s)| serde_json::json!({"text": text, "strength": s})).collect();
        serde_json::json!({"step": step, "questions": [{"question": question, "answers": answers}], "left_out": left_out}).to_string()
    };
    let none = run_page::answers(&dir.join(""), None);
    assert_eq!((none.steps.len(), none.questions.len()), (0, 0));
    let lines = [
        part(1, "a", &[("no", -0.5), ("yes", 0.5)], 0),
        part(2, "a", &[("old", 0.1)], 0),
        part(3, "a", &[("old", 0.1)], 0),
        part(2, "a", &[("no", -0.5)], 1), // carried on after step 1
        part(2, "a", &[("yes", 0.5)], 2),
        r#"{"step":3,"quest"#.into(), // cut short: a full disk
    ];
    fs::write(dir.join("answers.jsonl"), lines.join("\n")).unwrap();
    let newest = run_page::answers(&dir.join(""), None);
    assert_eq!((&*newest.steps, newest.step, newest.left_out), (&[1, 2][..], 2, 3));
    let texts = |view: &AnswersView| view.questions[0].answers.iter().map(|a| a.text.clone()).collect::<Vec<_>>();
    assert_eq!((newest.questions.len(), texts(&newest)), (1, vec!["yes".into(), "no".into()]));
    assert_eq!(run_page::answers(&dir.join(""), Some(1)).step, 1);
    assert_eq!(run_page::answers(&dir.join(""), Some(9)).step, 2);
}

#[test]
fn the_slowest_part_is_named() {
    for (parts, says) in [
        ([3.0, 0.5, 0.5], "Most of each step is training on the Mac."),
        ([0.5, 3.0, 0.5], "Most of each step is sending."),
        ([0.5, 0.5, 3.0], "Most of each step is waiting for your script."),
        ([1.0, 1.0, 1.5], "The biggest part of each step is waiting for your script."),
    ] {
        let run = job(&(1..=100).map(|i| step(i, f64::from(i) * 4.0, Some(parts))).collect::<Vec<_>>());
        let time = run_page::time(&run).unwrap();
        assert!(time.text.starts_with(says), "{}", time.text);
        assert!((99..=101).contains(&(time.mac + time.sending + time.script)));
        assert_eq!((time.steps.len(), time.steps[0].step, time.steps[59].step), (60, 41, 100));
    }
}

#[test]
fn ten_thousand_steps_are_quick_to_show() {
    let run = job(&(1..=10_000).map(|i| step(i, f64::from(i), Some([0.5, 0.25, 0.25]))).collect::<Vec<_>>());
    let began = std::time::Instant::now();
    let numbers = run_page::numbers(&run);
    assert!(began.elapsed().as_millis() < 200, "{:?}", began.elapsed());
    assert!(numbers.iter().all(|n| n.points.len() <= 241 && n.points.last().unwrap().0 == 10_000));
}

#[test]
fn saved_states_have_our_name_and_the_newest_of_each() {
    let saved = |step: u32, name: &str, kind: &str| {
        format!(
            r#"{{"event":"checkpoint","step":{step},"path":"tinker://r:train:0/{kind}/{name}","kind":"{kind}","time":"2026-12-29T10:00:00.123456+00:00"}}"#
        )
    };
    let run = job(&[
        saved(5, "carry-on-0", "weights"),
        saved(10, "final", "sampler_weights"),
        saved(15, "carry-on-0", "weights"),
    ]);
    let shown: Vec<_> =
        run_page::saved(&run, None).into_iter().map(|s| (s.step, s.path, s.to_ask, s.kept_until)).collect();
    let until = Some(1_798_624_800_000.0); // a day later
    assert_eq!(
        shown,
        [
            (15, "postlab://r:train:0/weights/carry-on-0".into(), false, until),
            (10, "postlab://r:train:0/sampler_weights/final".into(), true, until),
        ]
    );
    // As `gateway/runs.py` names them.
    let folder = TempDir::new();
    std::fs::create_dir_all(folder.join("states/r-train-0-weights-carry-on-0")).unwrap();
    let here: Vec<_> = run_page::saved(&run, Some(&folder.join(""))).into_iter().map(|s| s.here).collect();
    assert_eq!(here, [true, false]);
}

#[test]
fn a_run_from_code_has_its_own_words() {
    let mut run = Job::new("j");
    let mut says = |phase: Phase| {
        run.phase = phase;
        run_page::status(&run, false).0
    };
    let failed = |code: &str| Phase::Failed { code: code.into(), message: String::new() };
    assert_eq!(says(Phase::Running), "Waiting for its first step");
    assert_eq!(says(Phase::Cancelled), "Stopped by you");
    assert_eq!(says(failed("stopped_by_host")), "Stopped by the host");
    assert_eq!(says(failed("on_battery")), "Cut off");
    assert_eq!(says(failed("cut_off")), "Cut off");
    assert_eq!(says(failed("invalid_request")), "Failed");
    run.waiting = Some("unavailable".into());
    run.phase = Phase::Running;
    assert_eq!(run_page::status(&run, false).0, "No connection");
}

#[test]
fn a_recipes_run_can_carry_on_while_its_state_is_there() {
    let dir = TempDir::new();
    let meta = |run: &str| -> JobMeta {
        serde_json::from_value(serde_json::json!({
            "job_id": "j", "source": "code", "base_model": "m", "host_name": "Studio",
            "created_at": "2026-12-29T10:00:00Z", "training_run_id": run,
        }))
        .unwrap()
    };
    let folder = dir.join("calm-lark-1");
    fs::create_dir_all(&folder).unwrap();
    let write = |state: serde_json::Value| {
        fs::write(folder.join("run.json"), serde_json::json!({"status": "failed", "state": state}).to_string())
            .unwrap();
        Recipe::of(&meta("calm-lark-1"), &dir.0)
    };
    assert!(write(serde_json::Value::Null).is_none()); // from before PostLab wrote down its Python
    fs::write(folder.join("python"), "/bin/sh").unwrap();
    let asking = Recipe::of(&meta("calm-lark-1:answers"), &dir.0); // a teacher's answers are part of it
    assert!(asking.unwrap().can_carry_on());
    let now = time::OffsetDateTime::now_utc().unix_timestamp();
    let fresh = write(serde_json::json!({"path": "p", "step": 40, "time": now - 60})).unwrap();
    assert!(fresh.can_carry_on() && fresh.words().contains("from step 40"));
    let old = write(serde_json::json!({"path": "p", "step": 40, "time": now - 25 * 3600})).unwrap();
    assert!(!old.can_carry_on() && old.words().contains("its saved state is gone"));
    assert!(write(serde_json::Value::Null).unwrap().words().contains("start over"));
    // An ID can't lead out of the folder.
    assert!(Recipe::of(&meta("../calm-lark-1"), &dir.0).is_none());
}
