mod common;

use std::fs;
use std::path::{Path, PathBuf};

use common::*;
use postlab_core::events::ProgressEvent;
use postlab_core::hosts::HostConnection;
use postlab_core::jobs::*;
use postlab_core::run_page;
use postlab_core::tryit::TryItTarget;
use time::OffsetDateTime;
use time::format_description::well_known::Rfc3339;

const MODEL: &str = "unsloth/Qwen2.5-0.5B-Instruct-bnb-4bit";

fn host() -> HostConnection {
    HostConnection { endpoint_id: "f".repeat(64), port: 50_001, key: "renter-key-0123456789abcdef".into() }
}

struct Fixture {
    jobs: Jobs,
    dir: TempDir,
}

fn setup(env: &[(&str, &str)]) -> Fixture {
    let dir = TempDir::new();
    let helpers = fake_helpers(&dir, env);
    Fixture { jobs: Jobs::new(helpers, dir.join("jobs"), unwatched()), dir }
}

impl Fixture {
    fn phase(&self, id: &str) -> Phase {
        self.jobs.job(id).unwrap().phase
    }

    fn statuses(&self) -> Vec<(String, &'static str)> {
        self.jobs.past().into_iter().map(|job| (job.id, job.status)).collect()
    }
}

// The job itself

fn event(json: &str) -> ProgressEvent {
    ProgressEvent::parse(json).unwrap()
}

fn step(step: u32, elapsed: f64, loss: f64) -> ProgressEvent {
    event(&format!(r#"{{"event":"step","step":{step},"loss":{loss},"tokens":100,"lr":0.0001,"elapsed_s":{elapsed}}}"#))
}

fn started(steps: u32) -> Job {
    let mut job = Job::new("j_x");
    job.apply(event(&format!(r#"{{"event":"started","job_id":"j_x","steps":{steps},"examples":5}}"#)));
    job
}

fn steps(job: &Job) -> Vec<u32> {
    job.points.iter().map(|p| p.step).collect()
}

/// The recording of a real job whose engine was killed at step 14.
fn resumed_job(folder: &Path) {
    fs::create_dir_all(folder).unwrap();
    fs::copy(fixture("job_resumed.jsonl"), folder.join("progress.jsonl")).unwrap();
}

#[test]
fn replaying_a_real_resumed_job() {
    let dir = TempDir::new();
    resumed_job(&dir.0);
    let job = Job::replay(&dir.0).unwrap();
    assert_eq!((job.total_steps, &job.phase), (Some(30), &Phase::Done));
    // Steps 11 to 14 ran twice; after the resume only the second run counts.
    assert_eq!(steps(&job), (1..=30).collect::<Vec<_>>());
    assert_eq!((job.checkpoints.as_slice(), job.resumed_from), ([10, 20, 30].as_slice(), Some(10)));
    assert!(job.adapter_dir.as_ref().unwrap().ends_with("adapter"));
    assert_eq!(job.compares.len(), 5);
    let done = job.done.as_ref().unwrap();
    assert_eq!((done.first_loss, done.final_loss), (job.points[0].loss, job.points[29].loss));
    assert_eq!((job.current_step(), job.eta()), (30, None));
    assert_eq!(job.host.as_ref().unwrap().chip, "Apple M2");
    assert_eq!(job.trend(), Trend::Learning);
}

#[test]
fn pace_and_time_left_come_from_recent_steps() {
    let mut job = started(10);
    assert_eq!((&job.phase, job.eta(), job.tokens_per_second()), (&Phase::Running, None, None));
    (1..=4).for_each(|n| job.apply(step(n, n.into(), 1.0)));
    assert_eq!((job.seconds_per_step(), job.tokens_per_second(), job.eta()), (Some(1.0), Some(100.0), Some(6.0)));
    assert_eq!(job.progress_text(), "Step 4 of 10");
    let mut job = started(30);
    (1..=5).for_each(|n| job.apply(step(n, f64::from(n) * 10.0, 1.0))); // slow start: model loading
    (6..=20).for_each(|n| job.apply(step(n, 50.0 + f64::from(n - 5), 1.0))); // then 1 s a step
    assert_eq!((job.seconds_per_step(), job.eta()), (Some(1.0), Some(10.0)));
}

#[test]
fn the_gap_of_a_resume_is_not_counted_in_the_pace() {
    let mut job = started(10);
    (1..=3).for_each(|n| job.apply(step(n, n.into(), 1.0)));
    let checkpoint = event(r#"{"event":"checkpoint","step":2,"path":"postlab://s_a/weights/step-2"}"#);
    job.apply(checkpoint.clone());
    job.apply(checkpoint); // a repeated line is one marker
    assert_eq!(job.checkpoints, [2]);
    job.apply(event(r#"{"event":"resumed","from_step":2}"#));
    assert_eq!(steps(&job), [1, 2]);
    (3..=5).for_each(|n| job.apply(step(n, 47.0 + f64::from(n), 1.0)));
    assert_eq!((job.seconds_per_step(), job.eta(), job.resumed_from), (Some(1.0), Some(5.0), Some(2)));
}

#[test]
fn an_unplugged_host_makes_the_job_wait_then_it_carries_on() {
    let mut job = started(10);
    (1..=4).for_each(|n| job.apply(step(n, n.into(), 1.0)));
    job.apply(event(r#"{"event":"waiting","reason":"on_battery"}"#));
    assert!(job.phase.is_running());
    assert_eq!((job.waiting.as_deref(), job.eta(), job.tokens_per_second()), (Some("on_battery"), None, None));
    assert_eq!(job.progress_text(), "Waiting at step 4 of 10");
    job.apply(event(r#"{"event":"resumed","from_step":2}"#));
    assert_eq!((job.waiting.as_deref(), job.resumed_from), (None, Some(2)));
    assert_eq!(job.progress_text(), "Step 2 of 10");
}

#[test]
fn a_download_says_how_long_it_took() {
    let mut job = started(10);
    job.apply(event(r#"{"event":"adapter","dir":"/x","bytes":65104742,"seconds":14.8}"#));
    assert_eq!(job.download_text().as_deref(), Some("65 MB in 15 s"));
    job.apply(event(r#"{"event":"adapter","dir":"/x","bytes":65104742,"seconds":1204.0}"#));
    assert_eq!(job.download_text().as_deref(), Some("65 MB in 20 min"));
    job.apply(event(r#"{"event":"adapter","dir":"/x"}"#)); // 0.4.0 didn't say
    assert_eq!(job.download_text(), None);
}

#[test]
fn what_the_loss_says() {
    let trend = |losses: &[f64]| {
        let mut job = started(100);
        for (i, loss) in losses.iter().enumerate() {
            job.apply(step(i as u32 + 1, i as f64, *loss));
        }
        job.trend()
    };
    assert_eq!(trend(&[]), Trend::TooEarly);
    assert_eq!(trend(&[4.0, 3.0, 2.0, 1.0, 1.0, 1.0, 1.0, 1.0, 1.0]), Trend::TooEarly); // 9 steps
    assert_eq!(trend(&[4.0, 3.0, 2.0, 1.0, 1.0, 1.0, 1.0, 1.0, 1.0, 1.0]), Trend::Learning);
    assert_eq!(trend(&[2.0; 12]), Trend::Flat);
    // One bad step at the end doesn't turn it around.
    assert_eq!(trend(&[4.0, 4.0, 4.0, 2.0, 2.0, 2.0, 2.0, 2.0, 2.0, 4.0]), Trend::Learning);
    assert_eq!(trend(&[1.0, 1.0, 1.0, 1.0, 1.0, 2.0, 2.0, 2.0, 2.0, 2.0]), Trend::GoingUp);
}

#[test]
fn a_failed_job_keeps_its_code_and_says_it_plainly() {
    let mut job = started(10);
    job.apply(step(1, 1.0, 1.0));
    job.apply(event(r#"{"event":"error","code":"on_battery","message":"The host went on battery."}"#));
    let phase = Phase::Failed { code: "on_battery".into(), message: "The host went on battery.".into() };
    assert_eq!((&job.phase, job.eta()), (&phase, None));
    assert_eq!(job.failure_text().unwrap(), "The host Mac was unplugged.");
}

#[test]
fn a_job_cut_off_by_quitting_is_stopped_and_a_cancelled_one_cancelled() {
    let dir = TempDir::new();
    let recording = fs::read_to_string(fixture("job_resumed.jsonl")).unwrap();
    let start = recording.lines().take(8).collect::<Vec<_>>().join("\n");
    fs::write(dir.join("progress.jsonl"), &start).unwrap();
    assert_eq!(Job::replay(&dir.0).unwrap().phase, Phase::Stopped);
    let cancelled = format!("{start}\nnot json\n{}", r#"{"event":"cancelled","step":2}"#);
    fs::write(dir.join("progress.jsonl"), cancelled).unwrap();
    assert_eq!(Job::replay(&dir.0).unwrap().phase, Phase::Cancelled);
}

#[test]
fn the_list_never_calls_an_ended_job_running() {
    let f = setup(&[]);
    let failed = r#"{"event":"error","code":"unavailable","message":"x"}"#;
    let (jobs, other) = (f.jobs.clone(), f.jobs.clone());
    let done = std::sync::Arc::new(std::sync::atomic::AtomicBool::new(false));
    let stop = done.clone();
    // As opening a page does, at any moment.
    let pages = std::thread::spawn(move || {
        while !stop.load(std::sync::atomic::Ordering::Relaxed) {
            other.reload();
            std::thread::sleep(std::time::Duration::from_micros(200)); // lets the others have the lock
        }
    });
    for _ in 0..30 {
        let folder = write_run(&f, "j_run", "a1", "");
        jobs.run_changed("j_run");
        fs::write(folder.join("progress.jsonl"), failed).unwrap(); // the gateway writes it first
        jobs.run_event("j_run", event(failed));
        assert!(jobs.current().is_none());
        for _ in 0..200 {
            assert!(jobs.past().iter().all(|job| job.status == "Failed"));
        }
        jobs.delete("j_run").unwrap();
    }
    done.store(true, std::sync::atomic::Ordering::Relaxed);
    pages.join().unwrap();
}

// The list

fn write_job(f: &Fixture, id: &str, host_id: &str, last_line: &str, hours_ago: i64, finished: bool) -> PathBuf {
    let folder = f.dir.join("jobs").join(id);
    fs::create_dir_all(folder.join("adapter")).unwrap();
    let now = OffsetDateTime::now_utc().replace_nanosecond(0).unwrap();
    JobMeta {
        job_id: id.into(),
        base_model: "m".into(),
        host_name: "Studio".into(),
        host_id: Some(host_id.into()),
        dataset_name: "d.jsonl".into(),
        steps: 1,
        created_at: now - time::Duration::hours(hours_ago),
        finished_at: finished.then_some(now),
        batch_size: None,
        learning_rate: None,
        rank: None,
        source: None,
        name: None,
        freed_at: None,
        more: serde_json::Map::new(),
    }
    .write(&folder)
    .unwrap();
    fs::write(folder.join("adapter/adapter_model.safetensors"), "weights").unwrap();
    fs::write(folder.join("progress.jsonl"), last_line).unwrap();
    f.jobs.reload();
    folder
}

const DONE: &str = r#"{"event":"done","first_loss":4.0,"final_loss":1.0,"session_id":"s_1","sampler_path":"postlab://s_1/sampler_weights/final"}"#;

#[test]
fn past_jobs_are_read_back_from_their_folders() {
    let f = setup(&[]);
    write_job(&f, "j_done", "a1", DONE, 1, false);
    let old = f.dir.join("jobs/j_old");
    resumed_job(&old);
    // As 0.2 wrote it: no host_id.
    let meta = r#"{"job_id":"j_old","base_model":"m","host_name":"friend","dataset_name":"pirate_toy.jsonl","steps":30,"created_at":"2026-12-21T10:00:00Z"}"#;
    fs::write(old.join("job.json"), meta).unwrap();
    fs::create_dir_all(f.dir.join("jobs/not-a-job")).unwrap();
    fs::create_dir_all(f.dir.join("run")).unwrap();
    f.jobs.reload();
    let past = f.jobs.past();
    assert_eq!(past.iter().map(|j| &j.id).collect::<Vec<_>>(), ["j_done", "j_old"]); // newest first, junk skipped
    assert_eq!((past[1].host_name.as_str(), past[1].status, past[1].host_id.as_ref()), ("friend", "Done", None));
    assert_eq!(past[1].final_loss, Some(1.5455904555046696));
    assert_eq!((past[1].glance.step, past[1].glance.curve.len()), (30, 30));
    assert_eq!(f.jobs.meta("j_old").unwrap().finished_at, None);

    // Done today, but 0.4 can't reach a 0.2 host: there's nothing to open it for.
    let today = OffsetDateTime::now_utc().format(&Rfc3339).unwrap();
    fs::write(old.join("job.json"), meta.replace("2026-12-21T10:00:00Z", &today)).unwrap();
    f.jobs.reload();
    assert!(f.jobs.past().iter().any(|j| j.id == "j_old" && !j.data_on_host));

    f.jobs.delete("j_old").unwrap();
    assert!(!old.exists());
    assert_eq!(f.jobs.meta("j_old"), None);
    fs::write(f.dir.join("job.json"), meta).unwrap();
    for elsewhere in ["../run", "..", ".", "", "not-a-job", "j_gone", "a/b"] {
        assert!(f.jobs.delete(elsewhere).is_err(), "{elsewhere}");
    }
    assert!(f.dir.join("run").exists() && f.dir.join("jobs/not-a-job").exists());
    assert!(f.jobs.job("../run").is_none());
}

#[test]
fn a_done_job_holds_its_host_until_finished() {
    let f = setup(&[]);
    write_job(&f, "j_open", "a1", DONE, 1, false);
    write_job(&f, "j_finished", "b1", DONE, 1, true);
    write_job(&f, "j_cancelled", "c1", r#"{"event":"cancelled","step":1}"#, 1, false);
    write_job(&f, "j_old", "d1", DONE, 25, false); // the host deleted it after 24 h
    let holding: Vec<_> = f.jobs.past().into_iter().filter(|j| j.data_on_host).map(|j| j.id).collect();
    assert_eq!(holding, ["j_open"]);
    assert_eq!(f.jobs.unfinished_job("a1").unwrap().id, "j_open");
    assert!(f.jobs.unfinished_job("b1").is_none() && f.jobs.unfinished_job("z1").is_none());
}

#[test]
fn saving_the_adapter_copies_it() {
    let f = setup(&[]);
    let folder = write_job(&f, "j_open", "a1", DONE, 1, false);
    let target = f.dir.join("saved");
    f.jobs.save_adapter("j_open", &target).unwrap();
    let file = target.join("adapter_model.safetensors");
    assert_eq!(fs::read_to_string(&file).unwrap(), "weights");
    assert!(folder.join("adapter/adapter_model.safetensors").exists()); // the job keeps its own
    // Saving over an earlier copy (the panel asked) replaces it, also after Finder looked at it.
    fs::write(&file, "old").unwrap();
    fs::write(target.join(".DS_Store"), "").unwrap();
    f.jobs.save_adapter("j_open", &target).unwrap();
    assert_eq!(fs::read_to_string(&file).unwrap(), "weights");
    // A failure leaves the old copy, and no half-made one beside it.
    fs::remove_dir_all(folder.join("adapter")).unwrap();
    assert!(f.jobs.save_adapter("j_open", &target).is_err());
    assert!(file.exists());
    let hidden = fs::read_dir(&f.dir.0).unwrap().flatten().filter(|e| e.file_name().as_encoded_bytes()[0] == b'.');
    assert_eq!(hidden.count(), 0);
}

#[test]
fn saving_the_adapter_never_replaces_something_else() {
    let f = setup(&[]);
    write_job(&f, "j_open", "a1", DONE, 1, false);
    let other = f.dir.join("Thesis");
    fs::create_dir(&other).unwrap();
    let mine = other.join("thesis.txt");
    fs::write(&mine, "irreplaceable").unwrap();
    for target in [&other, &mine] {
        let e = f.jobs.save_adapter("j_open", target).unwrap_err().to_string();
        assert!(e.contains("has other things in it"), "{e}");
    }
    assert_eq!(fs::read_to_string(&mine).unwrap(), "irreplaceable");
}

// Finish

fn target() -> TryItTarget {
    TryItTarget {
        host: host(),
        base_model: MODEL.into(),
        session_id: "s_abc123".into(),
        sampler_path: "postlab://s_abc123/sampler_weights/final".into(),
    }
}

#[test]
fn finish_closes_the_session_and_remembers_it() {
    let f = setup(&[]);
    let folder = write_job(&f, "j_open", &host().endpoint_id, DONE, 1, false);
    assert!(f.jobs.unfinished_job(&host().endpoint_id).is_some());
    assert_eq!(f.jobs.finish("j_open", &target()), Finished::Deleted);
    let args = recorded(&f.dir, ".close");
    assert!(args.contains("--session s_abc123") && args.contains("--host http://127.0.0.1:50001"));
    assert!(!args.contains(&host().key));
    let meta = JobMeta::read(&folder).unwrap();
    assert!(meta.finished_at.is_some() && meta.base_model == "m"); // the rest is kept
    let json: serde_json::Value = serde_json::from_slice(&fs::read(folder.join("job.json")).unwrap()).unwrap();
    let date = json["finished_at"].as_str().unwrap();
    assert!(date.len() == 20 && date.ends_with('Z'), "{date}"); // whole seconds, in UTC, as 0.2 wrote it
    assert!(f.jobs.unfinished_job(&host().endpoint_id).is_none());
}

#[test]
fn finishing_after_the_host_forgot_is_fine() {
    let f = setup(&[("FAKE_CLOSE_GONE", "1")]);
    write_job(&f, "j_open", "a1", DONE, 1, false);
    assert_eq!(f.jobs.finish("j_open", &target()), Finished::AlreadyGone);
    assert!(f.jobs.meta("j_open").unwrap().finished_at.is_some());
}

#[test]
fn a_failed_finish_says_why_and_can_be_retried() {
    let f = setup(&[("FAKE_CLOSE_FAIL", "1")]);
    write_job(&f, "j_open", "a1", DONE, 1, false);
    let why = "Can't reach the host. Check that it's awake, online and sharing.";
    assert_eq!(f.jobs.finish("j_open", &target()), Finished::Failed(why.into()));
    assert_eq!(f.jobs.meta("j_open").unwrap().finished_at, None);
}

/// From the first two-Mac test: the job's folder was dragged out of PostLab's storage, and the job
/// could no longer be finished, so the host stayed busy with its data.
#[test]
fn a_job_whose_folder_was_moved_away_can_still_be_finished() {
    let f = setup(&[]);
    let folder = write_job(&f, "j_open", "a1", DONE, 1, false);
    assert!(f.jobs.meta("j_open").is_some()); // the job was open
    fs::rename(&folder, f.dir.join("elsewhere")).unwrap();
    assert_eq!(f.jobs.meta("j_open").unwrap().host_name, "Studio");
    assert_eq!(f.jobs.finish("j_open", &target()), Finished::Deleted);
    assert!(f.jobs.meta("j_open").unwrap().finished_at.is_some());
    assert!(!folder.exists());
}

/// From the clean VM: PostLab was killed mid-job, and the only host stayed "Busy with a job" for 30
/// minutes. A failed job did the same: nobody closes its session.
#[test]
fn a_job_that_was_cut_off_or_failed_says_which_session_it_left() {
    let f = setup(&[]);
    let opened = r#"{"event":"session","session_id":"s_old"}
{"event":"session","session_id":"s_new"}
"#;
    let error = r#"{"event":"error","code":"not_finite","message":"x"}"#;
    let left = |id: &str| f.jobs.past().into_iter().find(|job| job.id == id).unwrap().left_session;
    write_job(&f, "j_cut", "a1", opened, 1, false);
    write_job(&f, "j_failed", "a2", &format!("{opened}{error}"), 1, false);
    assert_eq!((left("j_cut").as_deref(), left("j_failed").as_deref()), (Some("s_new"), Some("s_new")));
    assert!(f.jobs.uses("a1") && f.jobs.unfinished_job("a1").is_none()); // nothing there to try or finish
    write_job(&f, "j_cancelled", "a3", &format!("{opened}{}", r#"{"event":"cancelled","step":1}"#), 1, false);
    write_job(&f, "j_done", "a4", &format!("{opened}{DONE}"), 1, false);
    write_job(&f, "j_closed", "a5", opened, 1, true);
    write_job(&f, "j_long_ago", "a6", opened, 25, false);
    write_job(&f, "j_refused", "a7", error, 1, false);
    for id in ["j_cancelled", "j_done", "j_closed", "j_long_ago", "j_refused"] {
        assert_eq!(left(id), None, "{id}");
    }
    let summary = |id: &str| f.jobs.past().into_iter().find(|job| job.id == id).unwrap();
    assert_eq!(f.jobs.free(&summary("j_cut"), &host(), "s_new"), Finished::Deleted);
    assert_eq!(left("j_cut"), None);
    assert!(!recorded(&f.dir, ".close").contains("--keep-saved"));
}

// Runs from code

/// As the gateway writes it.
fn write_run(f: &Fixture, id: &str, host_id: &str, lines: &str) -> PathBuf {
    let folder = f.dir.join("jobs").join(id);
    fs::create_dir_all(&folder).unwrap();
    let now = OffsetDateTime::now_utc().replace_nanosecond(0).unwrap().format(&Rfc3339).unwrap();
    let about = serde_json::json!({
        "job_id": id, "source": "code", "created_at": now, "name": "my first", "base_model": "Qwen/Qwen3-8B",
        "rank": 32, "seed": 7, "run_id": "run-1", "from_state": null, "host_name": "Studio", "host_id": host_id,
    });
    fs::write(folder.join("job.json"), about.to_string()).unwrap();
    fs::write(folder.join("progress.jsonl"), lines).unwrap();
    folder
}

const RUN: &str = r#"{"event":"started","job_id":"j_run","host":{"chip":"Apple M1 Pro","memory_gb":16.0}}
{"event":"session","session_id":"s_1"}
{"event":"held_out","step":0,"loss":2.33,"tokens":604}
{"event":"step","step":1,"loss":2.0,"tokens":100,"examples":4,"lr":0.0002,"elapsed_s":1.0}
{"event":"step","step":2,"tokens":100,"examples":4,"lr":0.0002,"elapsed_s":2.0}
"#;

#[test]
fn a_run_from_code_is_followed() {
    let f = setup(&[]);
    write_run(&f, "j_run", "a1", "");
    assert!(f.jobs.run_changed("j_run"));
    assert!(!f.jobs.run_changed("j_run")); // it has a Mac now
    assert_eq!(f.statuses(), [("j_run".into(), "Running")]);
    assert!(f.jobs.delete("j_run").is_err()); // not while it runs
    RUN.lines().for_each(|line| f.jobs.run_event("j_run", event(line)));
    let job = f.jobs.current().unwrap();
    let glance = f.jobs.past().remove(0).glance; // as it is now, though nothing is on disk
    assert_eq!((glance.step, glance.loss, glance.curve.len()), (2, job.points[0].loss, 1));
    assert_eq!((job.total_steps, job.eta(), job.progress_text().as_str()), (None, None, "Step 2"));
    assert_eq!((job.held_out.as_slice(), job.points[1].loss), ([(0, 2.33)].as_slice(), None));
    write_run(&f, "j_second", "a2", "");
    f.jobs.run_changed("j_second");
    assert_eq!((f.jobs.running_count(), f.jobs.current().unwrap().id.as_str()), (2, "j_second"));
    f.jobs.stopping("j_run"); // the gateway's to do
    assert!(f.jobs.job("j_run").is_some_and(|job| job.cancelling && job.phase.is_running()));
    f.jobs.run_event("j_second", event(DONE));
    f.jobs.run_event("j_run", event(r#"{"event":"cancelled","step":2,"why":"You stopped this run in PostLab."}"#));
    assert_eq!((f.jobs.current(), f.phase("j_run")), (None, Phase::Cancelled));
}

/// As `gateway/runs.py` says it.
#[test]
fn a_run_that_waits_moves_and_lends_its_mac() {
    let mut job = Job::new("j_run");
    let mut say = |line: &str| {
        job.apply(event(line));
        let (status, _) = run_page::status(&job, false);
        (status, run_page::notes(&job, "Studio"))
    };
    let (status, notes) = say(r#"{"event":"waiting","reason":"no_mac","why":"Studio: busy with a job."}"#);
    assert_eq!(status, "Waiting for a Mac");
    assert_eq!(notes, ["Studio: busy with a job. This starts by itself once one is free. Keep PostLab open."]);
    assert_eq!(say(r#"{"event":"started","job_id":"j","host":{"chip":"Apple M2","memory_gb":8.0}}"#).1, [""; 0]);
    assert_eq!(say(r#"{"event":"step","step":1,"loss":2.0,"tokens":9,"lr":0.1,"elapsed_s":1.0}"#).0, "Training");
    let (_, notes) = say(r#"{"event":"cant_move","step":1}"#);
    assert_eq!(notes, ["Can't move: slow connection. If Studio leaves, another Mac has to do this run's steps again."]);
    let (status, notes) = say(r#"{"event":"waiting","reason":"moving","why":"Studio can't be reached."}"#);
    assert_eq!(status, "Moving to another Mac");
    assert_eq!(notes[0], "Studio can't be reached. This goes on at another Mac, from where it was.");
    assert_eq!(say(r#"{"event":"waiting","reason":"no_mac","why":"None."}"#).0, "Waiting for a Mac");
    let moved =
        "Moved to Apple M1 Pro at step 1, 1 step done again. Tiny rounding differences are normal between chips.";
    let host = r#""host":{"chip":"Apple M1 Pro","memory_gb":16.0}}"#;
    assert_eq!(say(&format!(r#"{{"event":"moved","step":1,"again":1,{host}"#)), ("Training", vec![moved.into()]));
    // Lent and had back isn't a move.
    let (status, notes) = say(r#"{"event":"waiting","reason":"lent","why":"Another run."}"#);
    assert_eq!((status, notes[1].as_str()), ("Its script uses another run", "Another run."));
    say(r#"{"event":"waiting","reason":"no_mac","why":"None."}"#);
    assert_eq!(say(&format!(r#"{{"event":"moved","step":1,"again":0,{host}"#)), ("Training", vec![moved.into()]));
    let (_, notes) = say(r#"{"event":"done","first_loss":2.0,"final_loss":1.0}"#);
    assert_eq!(notes, [moved]);
}

#[test]
fn a_run_whose_gateway_stopped_is_stopped_and_its_mac_freed_without_losing_what_it_saved() {
    let f = setup(&[]);
    let folder = write_run(&f, "j_run", "a1", RUN);
    f.jobs.run_changed("j_run");
    f.jobs.runs_gone();
    assert_eq!(f.statuses(), [("j_run".into(), "Stopped")]);
    let run = f.jobs.past().remove(0);
    assert_eq!((run.left_session.as_deref(), run.name.as_deref()), (Some("s_1"), Some("my first")));
    assert_eq!(f.jobs.free(&run, &host(), "s_1"), Finished::Deleted);
    assert!(recorded(&f.dir, ".close").contains("--session s_1 --keep-saved"));
    let run = f.jobs.past().remove(0);
    assert_eq!((run.left_session, run.saved_states), (None, true));
    assert!(f.jobs.uses("a1")); // so its Mac stays in PostLab
    let about: serde_json::Value = serde_json::from_slice(&fs::read(folder.join("job.json")).unwrap()).unwrap();
    assert_eq!((&about["seed"], &about["run_id"]), (&7.into(), &"run-1".into())); // nothing is lost
    assert!(about["finished_at"].is_null() && about["freed_at"].is_string());
}

#[test]
fn a_run_that_is_carried_on_keeps_its_steps() {
    let f = setup(&[]);
    let lost = r#"{"event":"error","code":"unavailable","message":"It can't be reached."}"#;
    write_run(&f, "j_run", "a1", &format!("{RUN}{lost}"));
    assert!(f.jobs.run_changed("j_run")); // the gateway opened it again
    f.jobs.run_event("j_run", event(r#"{"event":"started","job_id":"j_run","steps":4}"#));
    f.jobs.run_event("j_run", event(r#"{"event":"resumed","from_step":1}"#));
    let job = f.jobs.current().unwrap();
    assert_eq!((job.phase.clone(), job.progress_text().as_str()), (Phase::Running, "Step 1 of 4"));
    assert_eq!((job.points.len(), job.held_out.len()), (1, 1));
}

#[test]
fn the_running_one_is_on_top_and_a_long_curve_is_short_in_the_list() {
    let f = setup(&[]);
    let steps: String = (1..=10_000)
        .map(|step| {
            format!(
                "{{\"event\":\"step\",\"step\":{step},\"loss\":2.0,\"tokens\":10,\"lr\":1e-4,\"elapsed_s\":{step}}}\n"
            )
        })
        .collect();
    write_run(&f, "j_long", "a1", &steps);
    write_run(&f, "j_new", "a1", RUN);
    f.jobs.run_changed("j_long");
    let past = f.jobs.past();
    assert_eq!((past[0].id.as_str(), past[0].status), ("j_long", "Running"));
    assert_eq!((past[0].glance.step, past[0].glance.curve.len()), (10_000, 40));
}

#[test]
fn a_done_run_doesnt_hold_its_mac() {
    let f = setup(&[]);
    let done = r#"{"event":"done","session_id":"s_1","why":"The script ended."}"#;
    write_run(&f, "j_run", "a1", &format!("{RUN}{done}"));
    f.jobs.reload();
    let run = f.jobs.past().remove(0);
    assert_eq!((run.status, run.data_on_host, run.saved_states, run.final_loss), ("Done", false, true, None));
    assert!(f.jobs.unfinished_job("a1").is_none());
}
