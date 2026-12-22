//! Ported from SelfTestTests.swift and ChecklistTests.swift (the pirate rule is in formats.rs).

mod common;

use std::path::Path;

use common::*;
use postlab_core::events::{Compare, Done};
use postlab_core::process::ProcessRunner;
use postlab_core::selftest::{Checks, Phase, Run, SelfTest, last_test, save_report};
use serde_json::Value;
use time::OffsetDateTime;
use time::macros::datetime;

struct Fixture {
    test: SelfTest,
    runner: ProcessRunner,
    dir: TempDir,
}

impl Fixture {
    fn new(env: &[(&str, &str)]) -> Self {
        let dir = TempDir::new();
        let helpers = fake_helpers(&dir, env);
        let runner = helpers.runner.clone();
        let test = SelfTest::new(helpers, "/data/pirate_toy.jsonl".into(), dir.join("reports"), "0.4.0", unwatched());
        Self { test, runner, dir }
    }

    /// Runs it to its end, and until nothing is left running.
    fn run(env: &[(&str, &str)]) -> (Self, Run) {
        let f = Self::new(env);
        f.test.start(3);
        f.wait_for_the_end();
        let run = f.test.run();
        (f, run)
    }

    fn wait_for_the_end(&self) {
        wait_until("it ended", || !self.test.run().is_running() && self.runner.pids().is_empty());
        wait_until("its report was saved or not needed", || {
            let run = self.test.run();
            run.report.is_some() || run.phase == Phase::Failed("cancelled".into())
        });
    }

    fn report(&self, run: &Run) -> Value {
        serde_json::from_slice(&std::fs::read(run.report.as_ref().unwrap()).unwrap()).unwrap()
    }
}

// Running it

#[test]
fn a_run_collects_the_losses_and_cleans_up() {
    let f = Fixture::new(&[]);
    let job_dir = f.dir.join("run/selftest-job");
    std::fs::create_dir_all(&job_dir).unwrap();
    std::fs::write(job_dir.join("progress.jsonl"), "STALE-FROM-EARLIER-RUN").unwrap();
    f.test.start(3);
    f.wait_for_the_end();
    let run = f.test.run();
    assert_eq!(run.phase, Phase::Finished); // though one line wasn't JSON
    assert_eq!(run.points, [(1, 3.0), (2, 2.0), (3, 1.0)]);
    assert_eq!(run.done.as_ref().unwrap().final_loss, 1.0);
    assert_eq!(run.answers.len(), 5);
    assert_eq!(run.adapter_dir.as_deref(), Some(&*job_dir.join("adapter")));
    let checks = run.checks.unwrap();
    assert!(checks.loss_dropped && checks.adapter_saved && checks.learned_behavior && checks.passed());

    let args = recorded(&f.dir, "");
    let out = format!("--out {}", job_dir.display());
    // --close-at-end: a Self-test leaves nothing on the host.
    for part in ["--host http://127.0.0.1:4321", "--steps 3", "--data /data/pirate_toy.jsonl", "--close-at-end", &out] {
        assert!(args.contains(part), "{part} in {args}");
    }
    let progress = std::fs::read_to_string(job_dir.join("progress.jsonl")).unwrap();
    assert!(!progress.contains("STALE"));
    let files = std::fs::read_dir(f.dir.join("run")).unwrap().flatten().map(|e| e.file_name());
    assert_eq!(files.collect::<Vec<_>>(), ["selftest-job"]); // no key files left
}

#[test]
fn the_engine_and_the_recipe_each_get_their_own_key_file() {
    let (f, _) = Fixture::run(&[]);
    let (engine, recipe) = (recorded(&f.dir, ".engine"), recorded(&f.dir, ""));
    let key_file = |args: &str| args.split(' ').skip_while(|a| *a != "--key-file").nth(1).unwrap().to_string();
    assert_ne!(key_file(&engine), key_file(&recipe));
    let key = recorded(&f.dir, ".engine-key");
    assert!(key.len() >= 43 && key == recorded(&f.dir, ".recipe-key"));
    assert!(!engine.contains(&key) && !recipe.contains(&key)); // never on a command line
}

#[test]
fn an_error_event_fails_the_run() {
    let (f, run) = Fixture::run(&[("FAKE_RECIPE_FAIL", "1")]);
    assert_eq!(run.phase, Phase::Failed("insufficient_memory: not enough memory".into()));
    assert_eq!(run.points.len(), 2);
    assert!(run.checks.is_none() && run.answers.is_empty());
    let report = f.report(&run);
    assert_eq!(report["passed"], false);
    assert!(report["phase"].as_str().unwrap().starts_with("failed"));
}

#[test]
fn an_engine_that_cant_start_says_why() {
    let (_, run) = Fixture::run(&[("FAKE_ENGINE_FAIL", "1")]);
    let why = "the engine stopped (exit code 1): ModuleNotFoundError: No module named 'mlx'";
    assert_eq!(run.phase, Phase::Failed(why.into()));
}

#[test]
fn a_cancelled_run_stops_everything_and_saves_nothing() {
    let f = Fixture::new(&[("FAKE_HANG", "1")]);
    f.test.start(3);
    wait_until("it trains", || f.test.run().points.len() == 2);
    f.test.cancel();
    f.wait_for_the_end();
    assert_eq!(f.test.run().phase, Phase::Failed("cancelled".into()));
    assert_eq!(last_test(&f.dir.join("reports")), None); // it says nothing about this Mac
    // Cancelled before anything has even started.
    f.test.start(3);
    f.test.cancel();
    f.wait_for_the_end();
    assert_eq!(f.test.run().phase, Phase::Failed("cancelled".into()));
}

#[test]
fn a_new_run_waits_until_the_last_ones_children_are_gone() {
    let f = Fixture::new(&[("FAKE_LINGER", "0.4")]);
    f.test.start(3);
    wait_until("it finished", || f.test.run().phase == Phase::Finished);
    // The report is there the moment it's done, though the recipe is still shutting down.
    wait_until("the report was saved", || f.test.run().report.is_some());
    assert!(!f.runner.pids().is_empty());
    let report = f.report(&f.test.run());
    assert_eq!(report["passed"], true);
    assert!(report["elapsed_s"].is_number());
    f.test.start(3);
    assert_eq!(f.test.run().phase, Phase::StartingEngine);
    f.wait_for_the_end();
    assert_eq!((f.test.run().phase, f.test.run().points.len()), (Phase::Finished, 3));
}

// The checklist

fn answers(finetuned: usize, base: usize, total: usize) -> Vec<Compare> {
    let answer = |pirate: bool| if pirate { "Arr, matey!" } else { "Plain answer." }.to_string();
    (0..total)
        .map(|i| Compare { prompt: format!("q{i}"), base: answer(i < base), finetuned: answer(i < finetuned) })
        .collect()
}

fn done(first_loss: f64, final_loss: f64) -> Done {
    Done { first_loss, final_loss, session_id: None, sampler_path: None }
}

fn adapter(files: &[&str]) -> TempDir {
    let dir = TempDir::new();
    files.iter().for_each(|f| std::fs::write(dir.join(f), "x").unwrap());
    dir
}

const BOTH: [&str; 2] = ["adapters.safetensors", "adapter_config.json"];

#[test]
fn all_three_checks_pass() {
    let checks = Checks::new(Some(&done(4.62, 1.01)), Some(&adapter(&BOTH).0), &answers(5, 0, 5));
    assert!(checks.passed());
    assert_eq!((checks.finetuned_pirate, checks.base_pirate, checks.answers), (5, 0, 5));
    let rows = checks.rows();
    let titles = ["Loss dropped by at least 40%", "Adapter saved", "Learned the behavior (4 or more of 5)"];
    assert_eq!(rows.each_ref().map(|r| r.title), titles);
    assert!(rows.iter().all(|r| r.passed));
    assert_eq!(rows[0].detail, "4.62 → 1.01 (78% lower)");
    assert_eq!(rows[1].detail, "adapters.safetensors and adapter_config.json");
    assert_eq!(rows[2].detail, "Fine-tuned 5 of 5 pirate, base 0 of 5");
}

#[test]
fn the_loss_must_drop_below_60_percent() {
    let dir = adapter(&BOTH);
    let check = |done: Option<Done>| Checks::new(done.as_ref(), Some(&dir.0), &answers(5, 0, 5));
    for (last, ok) in [(2.39, true), (2.4, false), (3.9, false), (4.5, false)] {
        let checks = check(Some(done(4.0, last)));
        assert!(checks.loss_dropped == ok && checks.passed() == ok, "{last}");
    }
    assert!(!check(None).passed());
}

#[test]
fn the_adapter_needs_both_files() {
    let check = |dir: Option<&Path>| Checks::new(Some(&done(4.0, 1.0)), dir, &answers(5, 0, 5));
    for files in [&BOTH[..1], &BOTH[1..], &[]] {
        assert!(!check(Some(&adapter(files).0)).passed(), "{files:?}");
    }
    assert!(!check(None).adapter_saved);
    let folder_instead = adapter(&BOTH[1..]);
    std::fs::create_dir(folder_instead.join(BOTH[0])).unwrap();
    assert!(!check(Some(&folder_instead.0)).adapter_saved);
}

#[test]
fn learned_needs_4_of_5_fine_tuned_and_at_most_1_base() {
    let dir = adapter(&BOTH);
    for (finetuned, base, total, ok) in
        [(4, 1, 5, true), (5, 0, 5, true), (3, 0, 5, false), (5, 2, 5, false), (4, 0, 4, false)]
    {
        let checks = Checks::new(Some(&done(4.0, 1.0)), Some(&dir.0), &answers(finetuned, base, total));
        assert_eq!(checks.learned_behavior, ok, "{finetuned} {base} {total}");
        assert_eq!((checks.finetuned_pirate, checks.base_pirate), (finetuned, base));
    }
}

// The report

#[test]
fn the_report_has_the_checks_and_the_answers() {
    let (f, run) = Fixture::run(&[]);
    let path = save_report(&run, "0.4.0", OffsetDateTime::UNIX_EPOCH, &f.dir.0).unwrap();
    assert_eq!(path, f.dir.join("selftest-1970-01-01T00-00-00Z.json"));
    let json: Value = serde_json::from_slice(&std::fs::read(path).unwrap()).unwrap();
    assert_eq!((&json["passed"], &json["app_version"]), (&true.into(), &"0.4.0".into()));
    for check in ["loss_dropped", "adapter_saved", "learned_behavior"] {
        assert_eq!(json["checks"][check], true, "{check}");
    }
    let answers = json["answers"].as_array().unwrap();
    assert_eq!(answers.len(), 5);
    assert_eq!((&answers[0]["prompt"], &answers[0]["finetuned_pirate"]), (&"Question 1?".into(), &true.into()));
    assert_eq!(answers[0]["base_pirate"], false);
    assert_eq!(json["host"]["chip"], "Apple M2");
}

#[test]
fn a_finished_run_with_a_failed_check_isnt_a_pass() {
    let (f, run) = Fixture::run(&[("FAKE_NO_ADAPTER", "1")]);
    assert_eq!(run.phase, Phase::Finished);
    let checks = run.checks.as_ref().unwrap();
    assert!(!checks.adapter_saved && checks.loss_dropped && checks.learned_behavior && !checks.passed());
    let report = f.report(&run);
    assert_eq!((&report["passed"], &report["checks"]["adapter_saved"]), (&false.into(), &false.into()));
    assert!(!last_test(&f.dir.join("reports")).unwrap().passed);
}

#[test]
fn the_last_self_test_is_read_back() {
    let dir = TempDir::new();
    assert_eq!(last_test(&dir.0), None);
    for (name, json) in [
        ("selftest-2026-12-20T10-00-00Z.json", r#"{"date":"2026-12-20T10:00:00Z","passed":false}"#),
        ("selftest-2026-12-21T10-00-00Z.json", r#"{"date":"2026-12-21T10:00:00Z","passed":true}"#),
    ] {
        std::fs::write(dir.join(name), json).unwrap();
    }
    let last = last_test(&dir.0).unwrap();
    assert!(last.passed && last.date == datetime!(2026-12-21 10:00 UTC));
}
