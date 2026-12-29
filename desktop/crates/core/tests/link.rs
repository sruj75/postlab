mod common;

use std::collections::BTreeSet;
use std::sync::Arc;
use std::thread;
use std::time::Duration;

use common::*;
use postlab_core::hosts::{HostLinks, Hosts, HttpProbe, PathKind};
use postlab_core::link::Links;
use postlab_core::process::ProcessRunner;
use postlab_core::secrets::MemorySecrets;
use postlab_core::settings::{Settings, SettingsData};

fn setup(env: &[(&str, &str)]) -> (Links, ProcessRunner, TempDir) {
    let dir = TempDir::new();
    let helpers = fake_helpers(&dir, env);
    let runner = helpers.runner.clone();
    (
        Links::with_retry(helpers, Arc::new(MemorySecrets::default()), unwatched(), Duration::from_millis(20)),
        runner,
        dir,
    )
}

fn id(letter: char) -> String {
    code(letter).endpoint_id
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
    links.keep(ids(""));
    wait_until("no helper is left", || runner.pids().is_empty());
}

#[test]
fn the_helper_runs_only_while_a_host_is_paired() {
    let (links, runner, dir) = setup(&[]);
    links.keep(ids(""));
    assert!(runner.pids().is_empty());
    links.keep(ids("a"));
    wait_until("a has a port and a path", || links.port(&id('a')) == Some(45_001) && direct(&links, 'a'));
    links.keep(ids("ab"));
    wait_until("b has a port", || links.port(&id('b')) == Some(45_002));
    assert_eq!((runner.pids().len(), lines(&dir, ".link-starts").len()), (1, 1)); // one helper for all hosts
    links.keep(ids("b"));
    assert!(links.port(&id('a')).is_none() && links.path(&id('a')).is_none());
    assert_eq!(links.port(&id('b')), Some(45_002));
    let close = format!(r#"{{"cmd":"close","id":"{}"}}"#, id('a'));
    wait_until("a is closed", || lines(&dir, ".link").last() == Some(&close));
    end(&links, &runner);
    thread::sleep(Duration::from_millis(150));
    assert!(runner.pids().is_empty()); // ended on purpose: not started again
}

#[test]
fn pairing_again_while_the_old_helper_is_leaving_works() {
    let (links, runner, _dir) = setup(&[]);
    links.keep(ids("a"));
    wait_until("a has a port", || links.port(&id('a')).is_some());
    links.keep(ids(""));
    links.keep(ids("a"));
    wait_until("one helper is left", || direct(&links, 'a') && runner.pids().len() == 1);
    thread::sleep(Duration::from_millis(100));
    assert!(direct(&links, 'a')); // the old one's end didn't disturb the new one
    links.keep(ids("ab"));
    wait_until("the new helper still listens", || links.port(&id('b')).is_some());
    end(&links, &runner);
}

#[test]
fn a_killed_helper_comes_back_on_the_same_ports() {
    let (links, runner, dir) = setup(&[]);
    links.keep(ids("a"));
    wait_until("a has a port", || links.port(&id('a')).is_some());
    links.keep(ids("ab"));
    wait_until("b has a port", || links.port(&id('b')).is_some());
    unsafe { libc::kill(runner.pids()[0] as i32, libc::SIGKILL) };
    wait_until("a second helper has both", || lines(&dir, ".link").len() == 4);
    assert_eq!((links.port(&id('a')), links.port(&id('b'))), (Some(45_001), Some(45_002)));
    let asked = |c, port| format!(r#"{{"cmd":"open","id":"{}","port":{port}}}"#, id(c));
    assert_eq!(lines(&dir, ".link")[2..], [asked('a', 45_001), asked('b', 45_002)]);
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
    unsafe { libc::kill(runner.pids()[0] as i32, libc::SIGKILL) };
    wait_until("a has another port", || links.port(&id('a')) == Some(46_001));
    end(&links, &runner);
}

#[test]
fn a_helper_that_keeps_stopping_says_why() {
    let (links, runner, dir) = setup(&[("FAKE_LINK_FAIL", "1")]);
    links.keep(ids("a"));
    wait_until("there's a problem", || links.problem().is_some_and(|p| p.ends_with("No module named 'iroh'")));
    assert!(links.port(&id('a')).is_none() && lines(&dir, ".link-starts").len() >= 2);
    links.keep(ids(""));
    assert_eq!(links.problem(), None);
    end(&links, &runner);
}

#[test]
fn the_helper_never_sees_a_key() {
    let (links, runner, dir) = setup(&[]);
    let settings = Settings::in_memory(SettingsData::default());
    let (keys, probe) = (Arc::new(MemorySecrets::default()), Arc::new(HttpProbe::default()));
    let hosts = Hosts::new(settings, keys, Arc::new(links), probe, unwatched());
    hosts.connect();
    let host = hosts.add(&code('a'), None, None).unwrap();
    wait_until("the link is up", || hosts.linked_count() == 1 && hosts.path(&host.id).is_some());
    assert_eq!(hosts.connection(&host.id).unwrap().port, 45_001);
    let seen = recorded(&dir, ".link") + &recorded(&dir, ".link-args");
    assert!(seen.contains(&code('a').endpoint_id) && !seen.contains(&code('a').key));
    hosts.disconnect();
    wait_until("no helper is left", || runner.pids().is_empty());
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
    links.keep(ids("a"));
    told.recv_timeout(Duration::from_secs(5)).unwrap();
    links.keep(ids(""));
}
