//! What a job's page shows beyond the curve (SPEC-dashboard).

mod common;

use std::fs;

use common::TempDir;
use postlab_core::events::ProgressEvent;
use postlab_core::jobs::{Job, JobMeta, Phase};
use postlab_core::run_page::{self, Recipe};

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
        run_page::status(&run).0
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
    assert_eq!(run_page::status(&run).0, "No connection");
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
