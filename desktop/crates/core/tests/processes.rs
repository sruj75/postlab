//! Ported from ProcessRunnerTests.swift.
mod common;

use std::thread;
use std::time::{Duration, Instant};

use common::*;
use postlab_core::keyfile;
use postlab_core::process::{Command, ProcessFailure, ProcessRunner};

const STUBBORN: &[(&str, &str)] = &[("STEP_DELAY", "5"), ("IGNORE_TERM", "1")];
const SLOW: &[(&str, &str)] = &[("STEP_DELAY", "5")];

#[test]
fn streams_stdout_lines_in_order() {
    let lines: Vec<_> = ProcessRunner::default().start(emit(0, &[])).unwrap().collect();
    assert_eq!(lines, [r#"{"n":1}"#, r#"{"n":2}"#, r#"{"n":3}"#]);
}

#[test]
fn ends_promptly_while_another_long_child_is_running() {
    let runner = ProcessRunner::default();
    let _long = runner.start(emit(0, SLOW)).unwrap();
    let start = Instant::now();
    runner.start(emit(0, &[])).unwrap().finish().unwrap();
    assert!(start.elapsed() < Duration::from_secs(2));
}

#[test]
fn children_launched_at_the_same_moment_dont_hold_each_others_pipes() {
    let runner = ProcessRunner::default();
    let _long: Vec<_> = (0..4)
        .map(|_| {
            let runner = runner.clone();
            thread::spawn(move || (0..5).map(|_| runner.start(sh("sleep 5")).unwrap()).collect::<Vec<_>>())
        })
        .collect();
    let start = Instant::now();
    for _ in 0..20 {
        runner.start(sh("echo hi")).unwrap().finish().unwrap();
    }
    assert!(start.elapsed() < Duration::from_secs(4), "{:?}", start.elapsed());
}

#[test]
fn a_non_zero_exit_carries_the_end_of_stderr() {
    let dir = TempDir::new();
    let log = dir.join("logs/child.log");
    let run = || {
        let command = Command { stderr_log: Some(log.clone()), ..emit(3, &[]) };
        let mut child = ProcessRunner::default().start(command).unwrap();
        assert_eq!(child.by_ref().count(), 3);
        child.finish()
    };
    let Err(ProcessFailure::Exited { code, stderr_tail }) = run() else { panic!("expected an error") };
    assert_eq!(code, 3);
    assert!(stderr_tail.contains("something went wrong"));
    // A second run the same day adds to the log.
    run().unwrap_err();
    assert_eq!(std::fs::read_to_string(&log).unwrap().matches("something went wrong").count(), 2);
}

#[test]
fn a_child_killed_by_a_signal_is_an_error() {
    let ended = ProcessRunner::default().start(sh("kill -9 $$")).unwrap().finish();
    assert!(matches!(ended, Err(ProcessFailure::Exited { code: -9, .. })), "{ended:?}");
}

#[test]
fn a_program_that_isnt_there_fails_to_launch() {
    let command = Command { program: "/nonexistent/python".into(), ..Command::default() };
    assert!(matches!(ProcessRunner::default().start(command), Err(ProcessFailure::LaunchFailed(_))));
}

#[test]
fn dropping_the_output_stops_the_process() {
    let runner = ProcessRunner::default();
    let child = runner.start(emit(0, SLOW)).unwrap();
    let pid = child.pid;
    assert!(is_alive(pid));
    drop(child);
    wait_until("it is gone", || !is_alive(pid) && runner.pids().is_empty());
}

#[test]
fn a_child_that_ignores_sigterm_is_killed() {
    let runner = ProcessRunner::new(Duration::from_millis(300));
    let mut child = runner.start(emit(0, STUBBORN)).unwrap();
    child.next(); // its trap is in place
    let (pid, start) = (child.pid, Instant::now());
    runner.stop(pid, None);
    child.finish().unwrap(); // we asked for it, so not an error
    assert!(!is_alive(pid));
    assert!((300..3000).contains(&start.elapsed().as_millis()));
}

#[test]
fn stopping_delivers_what_the_child_prints_on_its_way_out() {
    let runner = ProcessRunner::default();
    let mut child = runner.start(sh("trap 'echo bye; exit 0' TERM; echo hi; while :; do sleep 0.05; done")).unwrap();
    assert_eq!(child.next().as_deref(), Some("hi"));
    runner.stop(child.pid, None);
    assert_eq!(child.next().as_deref(), Some("bye"));
    assert_eq!(child.finish(), Ok(()));
}

#[test]
fn stop_all_stops_every_child_and_starts_no_more() {
    let runner = ProcessRunner::default();
    let children = [runner.start(emit(0, SLOW)).unwrap(), runner.start(emit(0, SLOW)).unwrap()];
    runner.stop_all(Duration::from_secs(2));
    wait_until("they are gone", || children.iter().all(|c| !is_alive(c.pid)));
    assert!(matches!(runner.start(emit(0, &[])), Err(ProcessFailure::LaunchFailed(_))));
}

#[test]
fn stop_all_kills_stubborn_children_and_deletes_key_files_before_returning() {
    let (runner, dir) = (ProcessRunner::default(), TempDir::new());
    let key = keyfile::write("k-0123456789abcdef", &dir.0).unwrap();
    let mut child = runner.start(Command { delete_after_exit: vec![key.clone()], ..emit(0, STUBBORN) }).unwrap();
    child.next();
    let start = Instant::now();
    runner.stop_all(Duration::from_millis(300));
    assert!(start.elapsed() < Duration::from_secs(1));
    assert!(!key.exists());
    wait_until("it is gone", || !is_alive(child.pid));
}

#[test]
fn lines_sent_to_stdin_reach_the_child() {
    let child = ProcessRunner::default().start(Command { with_input: true, ..sh("cat") }).unwrap();
    assert!(child.input.send("first"));
    assert!(child.input.send("second line"));
    child.input.close(); // end of input: cat exits 0
    assert!(!child.input.send("too late"));
    assert_eq!(child.collect::<Vec<_>>(), ["first", "second line"]);
}

#[test]
fn sending_to_a_child_that_stopped_reading_fails() {
    let runner = ProcessRunner::new(Duration::from_millis(200));
    let mut child = runner.start(Command { with_input: true, ..sh("exec 0<&-; echo closed; sleep 5") }).unwrap();
    child.next();
    let sent = (0..3).all(|_| child.input.send(&"x".repeat(100_000)));
    assert!(!sent);
}

#[test]
fn merged_stderr_arrives_with_the_lines() {
    let child = ProcessRunner::default().start(Command { merge_stderr: true, ..emit(0, &[]) }).unwrap();
    let lines: Vec<_> = child.collect();
    assert_eq!(lines.first().unwrap(), r#"{"n":1}"#);
    assert_eq!(lines.last().unwrap(), "something went wrong");
}
