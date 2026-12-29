mod common;

use std::collections::{BTreeMap, BTreeSet};
use std::sync::Arc;
use std::thread;
use std::time::Duration;

use common::*;
use postlab_core::hosts::{HostInfo, HostLinks, PathKind};
use postlab_core::identity::Id;
use postlab_core::link::Links;
use postlab_core::process::ProcessRunner;
use postlab_core::secrets::MemorySecrets;
use serde_json::{Value, json};

fn unstarted(env: &[(&str, &str)]) -> (Links, ProcessRunner, TempDir) {
    let dir = TempDir::new();
    let helpers = fake_helpers(&dir, env);
    let runner = helpers.runner.clone();
    let links = Links::with_retry(helpers, Arc::new(MemorySecrets::default()), unwatched(), Duration::from_millis(20));
    (links, runner, dir)
}

fn setup(env: &[(&str, &str)]) -> (Links, ProcessRunner, TempDir) {
    let parts = unstarted(env);
    parts.0.start();
    parts
}

/// These are known, and told nothing.
fn untold(letters: &str) -> BTreeMap<Id, Option<HostInfo>> {
    letters.chars().map(|letter| (real_id(letter), None)).collect()
}

fn real_id(letter: char) -> Id {
    id(letter).parse().unwrap()
}

fn ids(letters: &str) -> BTreeSet<String> {
    letters.chars().map(id).collect()
}

fn direct(links: &Links, letter: char) -> bool {
    links.path(&id(letter)).is_some_and(|p| p.kind == PathKind::Direct && p.rtt_ms == Some(3.0))
}

fn lines(dir: &TempDir, suffix: &str) -> Vec<String> {
    recorded(dir, suffix).lines().map(str::to_string).collect()
}

fn end(links: &Links, runner: &ProcessRunner) {
    links.stop();
    assert!(runner.pids().is_empty()); // it has had the time to say goodbye
}

fn kill(runner: &ProcessRunner) {
    unsafe { libc::kill(runner.pids()[0] as i32, libc::SIGKILL) };
}

#[test]
fn the_helper_runs_from_start_to_stop_also_with_nobody_to_reach() {
    let (links, runner, dir) = unstarted(&[]);
    links.keep(ids("a"));
    links.know(untold("c"));
    assert!(runner.pids().is_empty()); // PostLab's Python may not be there yet
    links.start();
    links.start();
    wait_until("a has a port and a path", || links.port(&id('a')) == Some(45_001) && direct(&links, 'a'));
    links.keep(ids("ab"));
    wait_until("b has a port", || links.port(&id('b')) == Some(45_002));
    links.keep(ids("b"));
    assert!(links.port(&id('a')).is_none() && links.path(&id('a')).is_none());
    assert_eq!(links.port(&id('b')), Some(45_002));
    links.keep(ids(""));
    links.know(untold(""));
    wait_until("it's told", || lines(&dir, ".link").last().is_some_and(|l| l == r#"{"cmd":"peers","macs":{}}"#));
    assert!(lines(&dir, ".link").contains(&format!(r#"{{"cmd":"close","id":"{}"}}"#, id('a'))));
    assert_eq!((runner.pids().len(), lines(&dir, ".link-starts").len()), (1, 1)); // still the first one
    end(&links, &runner);
    links.keep(ids("a"));
    links.know(untold("c"));
    thread::sleep(Duration::from_millis(150));
    assert!(runner.pids().is_empty()); // ended on purpose: not started again
}

#[test]
fn the_macs_we_know_are_there_or_gone() {
    let (links, runner, _dir) = setup(&[]);
    links.know(untold("ab"));
    let there = |letter| links.peer(&real_id(letter)).is_some_and(|p| p.kind == PathKind::Relay);
    wait_until("both are there", || there('a') && there('b'));
    links.know(untold("b"));
    assert!(!there('a') && there('b'));
    links.know(untold("bf")); // f is off
    wait_until("nothing else changes", || there('b') && links.peer(&real_id('f')).is_none());
    end(&links, &runner);
    assert!(!there('b'));
}

#[test]
fn each_is_told_what_is_new_for_it() {
    let (links, runner, dir) = unstarted(&[]);
    let idle = || Some(host_info("info_idle.json"));
    let told = |from: usize| -> Vec<Value> {
        lines(&dir, ".link").iter().skip(from).map(|line| serde_json::from_str(line).unwrap()).collect()
    };
    let peers = |letters: &str| {
        let macs: BTreeMap<_, _> = letters.chars().map(|letter| (id(letter), json!([]))).collect();
        json!({"cmd": "peers", "macs": macs})
    };
    let said = |letter, state: Option<HostInfo>| json!({"cmd": "say", "id": id(letter), "state": state});
    links.know([(real_id('a'), idle()), (real_id('b'), None)].into());
    links.start();
    wait_until("it has started", || told(0) == [peers("ab"), said('a', idle())]);
    links.know([(real_id('a'), idle()), (real_id('b'), None)].into());
    links.know([(real_id('a'), None), (real_id('b'), idle())].into());
    links.know(untold("a"));
    wait_until("only what's new is said", || told(2) == [said('a', None), said('b', idle()), peers("a")]);

    links.know([(real_id('a'), idle())].into());
    wait_until("it's told", || told(5) == [said('a', idle())]);
    kill(&runner);
    wait_until("the next one is told all of it", || told(6) == [peers("a"), said('a', idle())]);
    end(&links, &runner);
}

#[test]
fn a_new_helper_is_told_everything_again() {
    let (links, runner, dir) = setup(&[]);
    links.know(untold("ab"));
    wait_until("a is there", || links.peer(&real_id('a')).is_some());
    kill(&runner);
    wait_until("another one was told", || lines(&dir, ".link").len() == 2);
    assert_eq!(lines(&dir, ".link")[0], lines(&dir, ".link")[1]);
    wait_until("a is there again", || links.peer(&real_id('a')).is_some());
    end(&links, &runner);
}

#[test]
fn a_killed_helper_comes_back_on_the_same_ports() {
    let (links, runner, dir) = setup(&[]);
    links.keep(ids("a"));
    wait_until("a has a port", || links.port(&id('a')).is_some());
    links.keep(ids("ab"));
    wait_until("b has a port", || links.port(&id('b')).is_some());
    kill(&runner);
    wait_until("a second helper has both", || lines(&dir, ".link").len() == 6);
    assert_eq!((links.port(&id('a')), links.port(&id('b'))), (Some(45_001), Some(45_002)));
    let asked = |c, port| format!(r#"{{"cmd":"open","id":"{}","port":{port}}}"#, id(c));
    assert_eq!(lines(&dir, ".link")[4..], [asked('a', 45_001), asked('b', 45_002)]);
    wait_until("the path is known again", || direct(&links, 'a'));
    let identities = lines(&dir, ".link-identity"); // what hosts know this Mac by
    assert!(identities.len() == 2 && identities[0].len() == 43 && identities[0] == identities[1]);
    assert!(!recorded(&dir, ".link-args").contains(&identities[0]));
    assert_eq!(links.problem(), None);
    end(&links, &runner);
}

#[test]
fn a_port_taken_meanwhile_is_replaced() {
    let (links, runner, _dir) = setup(&[("FAKE_LINK_TAKEN", "45001")]);
    links.keep(ids("a"));
    wait_until("a has a port", || links.port(&id('a')) == Some(45_001));
    kill(&runner);
    wait_until("a has another port", || links.port(&id('a')) == Some(46_001));
    end(&links, &runner);
}

#[test]
fn a_helper_that_keeps_stopping_says_why() {
    let (links, runner, dir) = setup(&[("FAKE_LINK_FAIL", "1")]);
    links.keep(ids("a"));
    wait_until("there's a problem", || links.problem().is_some_and(|p| p.ends_with("No module named 'iroh'")));
    assert!(links.port(&id('a')).is_none() && lines(&dir, ".link-starts").len() >= 2);
    end(&links, &runner);
    assert_eq!(links.problem(), None);
}

#[test]
fn a_helper_that_listens_again_is_no_problem() {
    let (links, runner, dir) = setup(&[]);
    for starts in 1..=3 {
        wait_until("it has started", || lines(&dir, ".link-starts").len() == starts && !runner.pids().is_empty());
        kill(&runner);
    }
    wait_until("it listens", || lines(&dir, ".link-starts").len() == 4 && links.problem().is_none());
    end(&links, &runner);
}

#[test]
fn a_change_is_announced() {
    let dir = TempDir::new();
    let (tell, told) = std::sync::mpsc::channel();
    let links = Links::new(
        fake_helpers(&dir, &[]),
        Arc::new(MemorySecrets::default()),
        Arc::new(move || tell.send(()).unwrap_or(())),
    );
    links.know(untold("a"));
    links.start();
    told.recv_timeout(Duration::from_secs(5)).unwrap();
    links.stop();
}
