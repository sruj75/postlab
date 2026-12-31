mod common;

use std::collections::{BTreeMap, BTreeSet};
use std::sync::Arc;
use std::thread;
use std::time::{Duration, Instant};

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
    wait_until("a has a port", || links.port(&id('a')) == Some(45_001));
    links.keep(ids("ab"));
    wait_until("b has a port", || links.port(&id('b')) == Some(45_002));
    links.keep(ids("b"));
    assert_eq!(links.port(&id('a')), None);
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
    let there = |letter| links.path(&real_id(letter)).is_some_and(|p| p.kind == Some(PathKind::Relay));
    wait_until("both are there", || there('a') && there('b'));
    assert!(!links.is_new()); // so it's known by now who's there and who isn't
    links.know(untold("b"));
    assert!(!there('a') && there('b'));
    links.know(untold("bf")); // f is off
    wait_until("nothing else changes", || there('b') && links.path(&real_id('f')).is_none());
    end(&links, &runner);
    assert!(!there('b'));
}

#[test]
fn what_a_mac_says_of_itself_counts_until_its_gone() {
    let (links, runner, dir) = unstarted(&[]);
    let says = |event: &str, more: Value| {
        let mut line = json!({"event": event, "id": id('a')});
        line.as_object_mut().unwrap().extend(more.as_object().unwrap().clone());
        say(&dir, "link", &line.to_string());
    };
    links.know(untold("af"));
    links.start();
    wait_until("a is there", || links.path(&real_id('a')).is_some());
    assert!(links.state(&real_id('a')).is_none() && links.is_new()); // f may still come
    let mut info = host_info("info_idle.json");
    says("state", json!({"state": info}));
    wait_until("it's idle", || links.state(&real_id('a')).as_ref() == Some(&info));
    // Whatever it says, it's shown on one line.
    says(
        "state",
        json!({"state": {"chip": format!("Big\nMac\u{202e}{}", "x".repeat(900)), "memory_gb": -5.0,
        "macos": "26", "busy": true, "on_battery": false, "only_on_power": true, "battery_low": false,
        "max_model_gb": 1e300, "room_gb": -1.0, "available": true, "stays": 7.0, "helped_h": -1.0,
        "has_gb": {"unsloth/Qwen3-0.6B-bnb-4bit": 0.5, "<b>evil</b>": 1.0}, "version": "0.7.0", "yours": false, "new": "in 0.7"}}),
    );
    wait_until("it's busy", || links.state(&real_id('a')).is_some_and(|mac| mac.busy));
    info = links.state(&real_id('a')).unwrap();
    assert!(info.chip.starts_with("BigMacxxx") && info.chip.len() == 40);
    assert_eq!((info.memory_gb, info.max_model_gb), (0.0, 4096.0));
    assert_eq!((info.stays, info.helped_h, info.has_gb.len()), (1.0, 0.0, 1));
    says("state", json!({"state": {"another": "version"}}));
    wait_until("it can't be read", || links.state(&real_id('a')).is_none());
    says("state", json!({"state": host_info("info_idle.json")}));
    wait_until("it's back", || links.state(&real_id('a')).is_some());
    says("state", json!({"state": null}));
    wait_until("sharing is off", || links.state(&real_id('a')).is_none());
    says("state", json!({"state": host_info("info_idle.json")}));
    wait_until("it's on", || links.state(&real_id('a')).is_some());
    says("peer", json!({"there": true, "kind": null, "rtt_ms": null}));
    wait_until("nobody knows how, but it's there", || links.path(&real_id('a')).is_some_and(|p| p.kind.is_none()));
    says("peer", json!({"there": false}));
    wait_until("it's gone", || links.state(&real_id('a')).is_none() && links.path(&real_id('a')).is_none());
    end(&links, &runner);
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
    wait_until("a is there", || links.path(&real_id('a')).is_some());
    kill(&runner);
    // Not only that there's a second line: it may be half written.
    wait_until("another one was told the same", || {
        let told = lines(&dir, ".link");
        told.len() == 2 && told[0] == told[1]
    });
    wait_until("a is there again", || links.path(&real_id('a')).is_some());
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

#[test]
fn asleep_nobody_is_there_until_this_mac_wakes() {
    let (links, runner, dir) = setup(&[]);
    links.know(untold("a"));
    wait_until("a is there", || links.path(&real_id('a')).is_some());
    links.sleep(); // when it returns, everybody has heard
    assert_eq!(links.path(&real_id('a')), None);
    assert!(!links.is_new()); // nobody is waited for
    links.wake();
    assert!(links.is_new());
    wait_until("a is back", || links.path(&real_id('a')).is_some());
    assert!(!links.is_new());
    assert_eq!(lines(&dir, ".link-starts").len(), 1);
    end(&links, &runner);
}

#[test]
fn a_helper_that_starts_while_this_mac_sleeps_stays_quiet() {
    let (links, runner, dir) = setup(&[]);
    links.know(untold("a"));
    wait_until("a is there", || links.path(&real_id('a')).is_some());
    links.sleep();
    kill(&runner);
    wait_until("another one", || lines(&dir, ".link-starts").len() == 2);
    wait_until("it's told", || lines(&dir, ".link").iter().filter(|l| l.contains("peers")).count() == 2);
    let told = lines(&dir, ".link");
    assert!(told[told.len() - 2..].iter().any(|l| l == r#"{"cmd":"sleep"}"#), "{told:?}");
    assert!(told.last().unwrap().contains("peers"));
    end(&links, &runner);
}

#[test]
fn sleep_waits_a_second_at_most() {
    let (links, runner, _dir) = setup(&[("FAKE_LINK_STUCK", "1")]);
    links.know(untold("a"));
    wait_until("a is there", || links.path(&real_id('a')).is_some());
    let began = Instant::now();
    links.sleep();
    assert!((900..1500).contains(&began.elapsed().as_millis()), "{:?}", began.elapsed());
    end(&links, &runner);
    let began = Instant::now();
    links.sleep(); // and not at all when there's nobody to tell
    assert!(began.elapsed() < Duration::from_millis(100));
}
