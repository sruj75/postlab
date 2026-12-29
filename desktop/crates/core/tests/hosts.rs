mod common;

use std::collections::{BTreeMap, BTreeSet, HashMap};
use std::io::{BufRead, BufReader, Write};
use std::net::TcpListener;
use std::sync::{Arc, Mutex};
use std::thread;
use std::time::Duration;

use common::*;
use postlab_core::connections::TheirMac;
use postlab_core::hosts::*;
use postlab_core::secrets::{MemorySecrets, Secrets};
use postlab_core::settings::{Settings, SettingsData};
use postlab_core::sync::LockExt;

#[derive(Default)]
struct FakeProbe {
    answers: Mutex<HashMap<String, HostStatus>>,
    delay: Duration,
}

impl FakeProbe {
    fn set(&self, letter: char, status: HostStatus) {
        self.answers.locked().insert(mac(letter).id.to_string(), status);
    }
}

impl HostProbe for FakeProbe {
    fn status(&self, host: &HostConnection) -> HostStatus {
        thread::sleep(self.delay);
        let known = self.answers.locked().get(&host.endpoint_id).cloned();
        known.unwrap_or_else(|| HostStatus::Offline("no answer".into()))
    }
}

/// Gives every host it's asked to keep a port, unless told not to.
#[derive(Default)]
struct FakeLinks {
    kept: Mutex<BTreeSet<String>>,
    ports: Mutex<BTreeMap<String, u16>>,
    closed: bool,
    problem: Mutex<Option<String>>,
}

impl HostLinks for FakeLinks {
    fn keep(&self, ids: BTreeSet<String>) {
        *self.kept.locked() = ids.clone();
        let mut ports = self.ports.locked();
        for id in ids.into_iter().filter(|_| !self.closed) {
            let next = 50_001 + ports.len() as u16;
            ports.entry(id).or_insert(next);
        }
    }
    fn port(&self, id: &str) -> Option<u16> {
        self.ports.locked().get(id).copied()
    }
    fn path(&self, _: &str) -> Option<HostPath> {
        None
    }
    fn problem(&self) -> Option<String> {
        self.problem.locked().clone()
    }
}

struct Fixture {
    hosts: Hosts,
    settings: Settings,
    keys: Arc<MemorySecrets>,
    links: Arc<FakeLinks>,
    probe: Arc<FakeProbe>,
}

fn unconnected(settings: Settings, keys: Arc<MemorySecrets>, links: FakeLinks, probe: FakeProbe) -> Fixture {
    let (links, probe) = (Arc::new(links), Arc::new(probe));
    let hosts = Hosts::new(settings.clone(), keys.clone(), links.clone(), probe.clone(), unwatched());
    Fixture { hosts, settings, keys, links, probe }
}

fn fixture_with(settings: Settings, keys: Arc<MemorySecrets>) -> Fixture {
    let f = unconnected(settings, keys, FakeLinks::default(), FakeProbe::default());
    f.hosts.connect();
    f
}

fn new_fixture() -> Fixture {
    fixture_with(Settings::in_memory(SettingsData::default()), Arc::default())
}

fn names(f: &Fixture) -> Vec<String> {
    f.hosts.all().iter().map(SavedHost::display_name).collect()
}

fn idle() -> HostStatus {
    HostStatus::Online(host_info("info_idle.json"))
}

/// Asha's Mac, a, or somebody else's.
fn mac(letter: char) -> TheirMac {
    let owner = if letter == 'a' { "Asha" } else { "Ben" };
    TheirMac { id: id(letter).parse().unwrap(), owner: owner.into(), lending: true }
}

/// I'm connected with whoever has these.
fn follow(f: &Fixture, letters: &str) -> Vec<SavedHost> {
    f.hosts.follow_connections(&letters.chars().map(mac).collect::<Vec<_>>(), BTreeSet::new());
    f.hosts.all()
}

#[test]
fn a_connections_macs_are_hosts_also_after_a_restart() {
    let dir = TempDir::new();
    let open = || Settings::open(dir.join("settings.json"), SettingsData::default);
    let f = fixture_with(open(), Arc::default());
    f.probe.set('a', idle());
    let hosts = follow(&f, "ab");
    assert_eq!(f.links.kept.locked().len(), 2);
    assert_eq!(names(&f), ["Asha's Mac", "Ben's Mac"]);
    f.hosts.refresh();
    assert_eq!(names(&f), ["Asha's Apple M2, 8 GB", "Ben's Mac"]);
    let connection = f.hosts.connection(&hosts[0].id).unwrap();
    assert_eq!((&connection.endpoint_id, connection.base_url()), (&id('a'), "http://127.0.0.1:50001".into()));
    assert!(!format!("{connection:?}").contains(&connection.key));
    let again = fixture_with(open(), Arc::default());
    assert_eq!(names(&again), ["Asha's Apple M2, 8 GB", "Ben's Mac"]);
    // Nothing new changes nothing.
    let before = again.settings.get();
    follow(&again, "ab");
    assert_eq!(again.settings.get(), before);
}

#[test]
fn a_mac_goes_with_its_connection_and_returns_as_it_was() {
    let f = new_fixture();
    f.probe.set('a', idle());
    let a = follow(&f, "ab")[0].clone();
    f.hosts.refresh();
    follow(&f, "b");
    assert_eq!(*f.links.kept.locked(), [id('b')].into());
    assert!(f.hosts.status(&a.id).is_none() && f.hosts.connection(&a.id).is_none() && names(&f) == ["Ben's Mac"]);
    let back = follow(&f, "ab").into_iter().find(|h| h.id == a.id).unwrap();
    assert_eq!(back.display_name(), "Asha's Apple M2, 8 GB");
    // After a month away it's forgotten.
    follow(&f, "b");
    f.settings.update(|s| s.hosts.iter_mut().filter(|h| h.id == a.id).for_each(|h| h.away_since = Some(1.0)));
    follow(&f, "b");
    assert_eq!(f.settings.get().hosts.len(), 1);
}

#[test]
fn a_letter_still_gets_to_a_mac_thats_no_host_any_more() {
    let f = new_fixture();
    follow(&f, "a");
    f.hosts.follow_connections(&[], [id('a')].into());
    assert!(f.hosts.all().is_empty() && *f.links.kept.locked() == [id('a')].into());
    follow(&f, "");
    assert!(f.links.kept.locked().is_empty());
}

#[test]
fn nothing_is_linked_before_connect() {
    // PostLab's Python may still be installing: hosts are listed, but no helper starts.
    let settings = Settings::in_memory(SettingsData::default());
    let f = unconnected(settings, Arc::default(), FakeLinks::default(), FakeProbe::default());
    let a = follow(&f, "a")[0].clone();
    assert!(f.links.kept.locked().is_empty() && f.hosts.connection(&a.id).is_none());
    assert_eq!(f.hosts.linked_count(), 0);
    f.hosts.connect();
    assert!(f.hosts.connection(&a.id).is_some());
    assert_eq!(f.hosts.linked_count(), 1);
    f.hosts.disconnect();
    assert!(f.links.kept.locked().is_empty());
}

#[test]
fn refresh_asks_every_host_at_once() {
    let probe = FakeProbe { delay: Duration::from_millis(200), ..FakeProbe::default() };
    let settings = Settings::in_memory(SettingsData::default());
    let f = unconnected(settings, Arc::default(), FakeLinks::default(), probe);
    f.hosts.connect();
    let hosts = follow(&f, "abcef");
    f.probe.set('a', idle());
    let start = std::time::Instant::now();
    f.hosts.refresh();
    assert!(start.elapsed() < Duration::from_millis(600));
    assert_eq!(f.hosts.status(&hosts[0].id), Some(idle()));
    assert_eq!(f.hosts.status(&hosts[1].id), Some(HostStatus::Offline("no answer".into())));
}

#[test]
fn a_host_without_its_link_yet_is_still_being_checked() {
    let links = FakeLinks { closed: true, ..FakeLinks::default() };
    let settings = Settings::in_memory(SettingsData::default());
    let f = unconnected(settings, Arc::default(), links, FakeProbe::default());
    f.hosts.connect();
    let a = follow(&f, "a")[0].clone();
    f.hosts.refresh();
    assert_eq!(f.hosts.status(&a.id), Some(HostStatus::Checking));
    *f.links.problem.locked() = Some("The connection helper stopped.".into());
    f.hosts.refresh();
    assert_eq!(f.hosts.status(&a.id), Some(HostStatus::Offline("The connection helper stopped.".into())));
}

#[test]
fn two_of_the_same_kind_are_numbered_only_if_theyre_the_same_persons() {
    let f = new_fixture();
    "abc".chars().for_each(|letter| f.probe.set(letter, idle()));
    for letters in ["a", "ab", "abc"] {
        follow(&f, letters);
        f.hosts.refresh();
    }
    assert_eq!(names(&f), ["Asha's Apple M2, 8 GB", "Ben's Apple M2, 8 GB", "Ben's Apple M2, 8 GB (2)"]);
    assert_eq!(f.hosts.all()[2].mac(), "Apple M2, 8 GB (2)");
}

#[test]
fn a_mac_says_when_it_was_last_there() {
    let f = new_fixture();
    f.probe.set('a', idle());
    follow(&f, "a");
    assert_eq!(f.hosts.all()[0].seen, None);
    f.hosts.refresh();
    let seen = f.hosts.all()[0].seen.unwrap();
    f.settings.update(|s| s.hosts[0].seen = Some(seen - 60.0));
    f.hosts.refresh();
    assert_eq!(f.hosts.all()[0].seen, Some(seen - 60.0), "not saved every few seconds");
    f.settings.update(|s| s.hosts[0].seen = Some(seen - 7200.0));
    f.hosts.refresh();
    assert!(f.hosts.all()[0].seen.unwrap() >= seen);
}

#[test]
fn one_that_isnt_lent_says_so_unless_it_answers() {
    let f = new_fixture();
    f.hosts.follow_connections(&[TheirMac { lending: false, ..mac('a') }], BTreeSet::new());
    let a = f.hosts.all()[0].clone();
    f.hosts.refresh();
    assert_eq!(f.hosts.status(&a.id), Some(HostStatus::NotLending));
    f.probe.set('a', idle()); // it's on again, and the news is still on its way
    f.hosts.refresh();
    assert_eq!(f.hosts.status(&a.id), Some(idle()));
}

#[test]
fn hosts_from_before_connections_go_with_their_keys() {
    let old = |n: u32, letter: Option<char>| SavedHost {
        id: format!("OLD-{n}"),
        endpoint_id: letter.map(id),
        name: Some("Studio".into()),
        ..SavedHost::default()
    };
    let hosts = vec![old(1, None), old(2, Some('a')), old(3, Some('b'))];
    let keys = Arc::new(MemorySecrets::default());
    let accounts = ["rent-host-OLD-1", "rent-host-OLD-2", "rent-host-OLD-3", "list-token"];
    accounts.iter().for_each(|account| keys.set(account, "old-key").unwrap());
    let f = fixture_with(Settings::in_memory(SettingsData { hosts, ..SettingsData::default() }), keys);
    let kept = follow(&f, "a"); // the same Mac, by now of a connection
    assert_eq!((kept.len(), kept[0].id.as_str(), kept[0].owner.as_deref()), (1, "OLD-2", Some("Asha")));
    assert!(accounts.iter().all(|account| f.keys.get(account).unwrap().is_none()));
}

#[test]
fn a_host_removed_during_a_refresh_stays_removed() {
    let probe = FakeProbe { delay: Duration::from_millis(200), ..FakeProbe::default() };
    let settings = Settings::in_memory(SettingsData::default());
    let f = unconnected(settings, Arc::default(), FakeLinks::default(), probe);
    f.hosts.connect();
    let a = follow(&f, "a")[0].clone();
    f.probe.set('a', idle());
    thread::scope(|s| {
        s.spawn(|| f.hosts.refresh());
        thread::sleep(Duration::from_millis(50));
        follow(&f, "");
    });
    assert!(f.hosts.status(&a.id).is_none() && f.hosts.all().is_empty());
}

#[test]
fn status_labels() {
    for (file, label, takes_jobs) in [
        ("info_idle.json", "Idle", true),
        ("info_busy.json", "Training", false),
        ("info_battery.json", "On battery", false), // no only_on_power: an older engine
        ("info_battery_allowed.json", "Idle (on battery)", true),
        ("info_battery_low.json", "Battery low", false),
    ] {
        let status = HostStatus::Online(host_info(file));
        assert_eq!((status.label(), status.can_take_jobs()), (label, takes_jobs), "{file}");
    }
    assert!(!host_info("info_battery_allowed.json").battery_low);
    for (status, label) in [
        (HostStatus::NotLending, "Not lending"),
        (HostStatus::Offline("x".into()), "Offline"),
        (HostStatus::Checking, "Checking…"),
    ] {
        assert_eq!((status.label(), status.can_take_jobs()), (label, false));
    }
}

/// A tiny HTTP server with canned answers. Returns its port, and what it was asked.
fn serve(routes: &[(&str, u16, &str)]) -> (u16, Arc<Mutex<Vec<String>>>) {
    let listener = TcpListener::bind("127.0.0.1:0").unwrap();
    let port = listener.local_addr().unwrap().port();
    let asked = Arc::new(Mutex::new(Vec::new()));
    let log = asked.clone();
    let routes: HashMap<String, (u16, String)> = routes
        .iter()
        .map(|(path, status, file)| {
            (path.to_string(), (*status, std::fs::read_to_string(fixture(file)).unwrap_or_default()))
        })
        .collect();
    thread::spawn(move || {
        for stream in listener.incoming().flatten() {
            let mut stream = stream;
            let head: Vec<String> =
                BufReader::new(&stream).lines().map_while(Result::ok).take_while(|l| !l.is_empty()).collect();
            let path = head[0].split(' ').nth(1).unwrap().to_string();
            log.locked().push(head.join("\n"));
            let (status, body) = routes.get(&path).cloned().unwrap_or((404, String::new()));
            let extra = if status == 302 { "Location: /v1/elsewhere\r\n" } else { "" };
            let _ = write!(
                stream,
                "HTTP/1.1 {status} X\r\n{extra}Content-Type: application/json\r\nContent-Length: {}\r\nConnection: close\r\n\r\n{body}",
                body.len()
            );
        }
    });
    (port, asked)
}

fn probe(port: u16) -> HostStatus {
    HttpProbe::default().status(&HostConnection { endpoint_id: id('a'), port, key: "the-key".into() })
}

const HEALTHY: (&str, u16, &str) = ("/v1/health", 200, "health.json");

#[test]
fn an_idle_host_is_online_and_the_key_goes_only_to_info() {
    let (port, asked) = serve(&[HEALTHY, ("/v1/info", 200, "info_idle.json")]);
    assert_eq!(probe(port), idle());
    let asked = asked.locked();
    assert!(asked[0].starts_with("GET /v1/health ") && !asked[0].contains("the-key"));
    assert!(asked[1].starts_with("GET /v1/info ") && asked[1].contains("Bearer the-key"));
}

/// The engine closes a connection that's idle for 5 s, and we ask every 5 s: a question on the last
/// one's connection met it closing, and a healthy host was "Offline" (seen 2026-12-24).
#[test]
fn a_host_that_closes_used_connections_is_online() {
    let listener = TcpListener::bind("127.0.0.1:0").unwrap();
    let port = listener.local_addr().unwrap().port();
    thread::spawn(move || {
        for mut stream in listener.incoming().flatten() {
            thread::spawn(move || {
                let mut lines = BufReader::new(stream.try_clone().unwrap()).lines().map_while(Result::ok);
                let head: Vec<String> = lines.by_ref().take_while(|l| !l.is_empty()).collect();
                let file = if head[0].contains("health") { "health.json" } else { "info_idle.json" };
                let body = std::fs::read_to_string(fixture(file)).unwrap();
                let _ = write!(stream, "HTTP/1.1 200 X\r\nContent-Length: {}\r\n\r\n{body}", body.len());
                lines.next(); // a second question: gone without an answer
                let _ = stream.shutdown(std::net::Shutdown::Both);
            });
        }
    });
    assert_eq!(probe(port), idle());
}

#[test]
fn a_mac_that_doesnt_let_us_in_says_so() {
    let (port, _) = serve(&[HEALTHY, ("/v1/info", 401, "error_unauthorized.json")]);
    assert_eq!(probe(port), HostStatus::Offline("It didn't let this Mac in.".into()));
}

#[test]
fn no_answer_is_offline_with_a_reason() {
    let free = TcpListener::bind("127.0.0.1:0").unwrap().local_addr().unwrap().port();
    let HostStatus::Offline(why) = probe(free) else { panic!() };
    assert!(why.contains("Share this Mac") && !why.contains("127.0.0.1"));
}

/// Another version's engine: `/info` has other fields.
#[test]
fn a_host_on_another_version_says_to_update() {
    let (port, _) = serve(&[HEALTHY, ("/v1/info", 200, "health.json")]);
    let HostStatus::Offline(why) = probe(port) else { panic!() };
    assert_eq!(why, "The host has another version of PostLab. Update PostLab on both computers.");
}

#[test]
fn something_else_on_that_port_is_offline() {
    // It answers 200, but not like PostLab's /health, so it never gets the key.
    let (port, asked) = serve(&[("/v1/health", 200, "info_idle.json"), ("/v1/info", 200, "info_idle.json")]);
    assert!(matches!(probe(port), HostStatus::Offline(_)));
    assert_eq!(asked.locked().len(), 1);
    let (port, _) = serve(&[HEALTHY, ("/v1/info", 500, "health.json")]);
    assert!(matches!(probe(port), HostStatus::Offline(why) if why.contains("500")));
    // Nor is the key sent on to wherever a redirect points.
    let (port, asked) = serve(&[HEALTHY, ("/v1/info", 302, ""), ("/v1/elsewhere", 200, "info_idle.json")]);
    assert!(matches!(probe(port), HostStatus::Offline(_)));
    assert_eq!(asked.locked().len(), 2);
}

#[test]
fn settings_that_cant_be_read_are_kept_beside_the_new_ones() {
    let dir = TempDir::new();
    let file = dir.join("settings.json");
    std::fs::write(&file, "{not json").unwrap();
    let settings = Settings::open(file.clone(), SettingsData::default);
    assert_eq!(settings.get(), SettingsData::default());
    settings.update(|s| s.started = true);
    assert_eq!(std::fs::read_to_string(dir.join("settings.json.broken")).unwrap(), "{not json");
    assert!(Settings::open(file.clone(), SettingsData::default).get().started);
    // Fields a newer or older PostLab doesn't have fall back to their defaults.
    std::fs::write(&file, r#"{"started":true,"new":1,"memory_cap_percent":200}"#).unwrap();
    let data = Settings::open(file, || panic!("the file is there")).get();
    assert!(data.started && data.only_on_power && data.memory_cap_percent() == 90);
}
