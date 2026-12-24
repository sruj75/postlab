mod common;

use std::collections::{BTreeMap, BTreeSet, HashMap};
use std::io::{BufRead, BufReader, Write};
use std::net::TcpListener;
use std::sync::{Arc, Mutex};
use std::thread;
use std::time::Duration;

use common::*;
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
        self.answers.locked().insert(code(letter).endpoint_id, status);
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

#[test]
fn added_hosts_are_saved_with_the_key_only_in_the_keychain() {
    let dir = TempDir::new();
    let file = dir.join("settings.json");
    let open = || Settings::open(file.clone(), SettingsData::default);
    let f = fixture_with(open(), Arc::default());
    let host = f.hosts.add(&code('a'), Some("Studio"), None).unwrap();
    assert_eq!(f.keys.get(&format!("rent-host-{}", host.id)).unwrap(), Some(code('a').key));
    assert!(!std::fs::read_to_string(&file).unwrap().contains(&code('a').key));
    // A new launch sees the same host, and can reach it.
    let again = fixture_with(open(), f.keys.clone());
    assert_eq!(again.hosts.all(), std::slice::from_ref(&host));
    assert_eq!(names(&again), ["Studio"]);
    let connection = again.hosts.connection(&host.id).unwrap();
    assert_eq!(connection, HostConnection { endpoint_id: code('a').endpoint_id, port: 50_001, key: code('a').key });
    assert_eq!(connection.base_url(), "http://127.0.0.1:50001");
    assert!(!format!("{connection:?}").contains(&connection.key));
}

#[test]
fn pairing_again_with_the_same_mac_replaces_the_key() {
    let f = new_fixture();
    let first = f.hosts.add(&code('a'), Some("Studio"), None).unwrap();
    let mut rotated = code('a');
    rotated.key = "rotated-0123456789abcdef".into();
    let second = f.hosts.add(&rotated, None, None).unwrap();
    assert_eq!(second.id, first.id);
    assert_eq!(names(&f), ["Studio"]);
    assert_eq!(f.hosts.connection(&first.id).unwrap().key, rotated.key);
}

#[test]
fn removing_a_host_deletes_its_key_and_its_link() {
    let f = new_fixture();
    let a = f.hosts.add(&code('a'), None, None).unwrap();
    let b = f.hosts.add(&code('b'), None, None).unwrap();
    assert_eq!(f.links.kept.locked().len(), 2);
    f.hosts.remove(&a.id);
    assert_eq!(*f.links.kept.locked(), [code('b').endpoint_id].into());
    assert_eq!(f.hosts.all(), std::slice::from_ref(&b));
    assert_eq!(f.keys.get(&format!("rent-host-{}", a.id)).unwrap(), None);
    assert!(f.keys.get(&format!("rent-host-{}", b.id)).unwrap().is_some());
    assert_eq!(f.hosts.status(&a.id), None);
}

#[test]
fn nothing_is_linked_before_connect() {
    // PostLab's Python may still be installing: hosts are listed, but no helper starts.
    let settings = Settings::in_memory(SettingsData::default());
    let f = unconnected(settings, Arc::default(), FakeLinks::default(), FakeProbe::default());
    let a = f.hosts.add(&code('a'), None, None).unwrap();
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
    let hosts: Vec<_> = "abcde".chars().map(|c| f.hosts.add(&code(c), None, None).unwrap()).collect();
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
    let a = f.hosts.add(&code('a'), None, None).unwrap();
    f.hosts.refresh();
    assert_eq!(f.hosts.status(&a.id), Some(HostStatus::Checking));
    *f.links.problem.locked() = Some("The connection helper stopped.".into());
    f.hosts.refresh();
    assert_eq!(f.hosts.status(&a.id), Some(HostStatus::Offline("The connection helper stopped.".into())));
}

#[test]
fn a_host_is_named_after_its_chip_once_it_answers() {
    let f = new_fixture();
    f.hosts.add(&code('a'), None, None).unwrap();
    assert_eq!(names(&f), ["New host"]);
    f.probe.set('a', idle());
    f.hosts.refresh();
    assert_eq!(names(&f), ["Apple M2, 8 GB"]);
    // Kept while it's offline, also after a restart.
    assert_eq!(names(&fixture_with(f.settings.clone(), Arc::default())), ["Apple M2, 8 GB"]);
    // Two alike can still be told apart.
    f.hosts.add(&code('b'), None, None).unwrap();
    f.probe.set('b', idle());
    f.hosts.refresh();
    assert_eq!(names(&f), ["Apple M2, 8 GB", "Apple M2, 8 GB (2)"]);
}

#[test]
fn a_host_can_be_named_and_renamed() {
    let f = new_fixture();
    f.probe.set('a', idle());
    let a = f.hosts.add(&code('a'), Some("  Studio \n"), None).unwrap();
    f.hosts.refresh();
    assert_eq!(names(&f), ["Studio"]); // a name given by hand is never overwritten
    f.hosts.rename(&a.id, "Attic");
    assert_eq!(names(&f), ["Attic"]);
    f.hosts.rename(&a.id, "   "); // cleared: back to the chip and memory
    assert_eq!(names(&f), ["Apple M2, 8 GB"]);
}

const OLD_ID: &str = "0D9C5B52-6B0B-4C0F-9D32-0B9B5B3F2A11";

/// A host paired in 0.2: an address, no endpoint ID.
fn from_02() -> (Settings, Arc<MemorySecrets>) {
    let old = SavedHost {
        id: OLD_ID.into(),
        added_at: 1.0,
        old_address: Some("192.168.1.20:8790".into()),
        ..SavedHost::default()
    };
    let keys = Arc::new(MemorySecrets::default());
    keys.set(&format!("rent-host-{OLD_ID}"), "old-key-0123456789abcdef").unwrap();
    (Settings::in_memory(SettingsData { hosts: vec![old], ..SettingsData::default() }), keys)
}

#[test]
fn a_host_from_02_stays_listed_and_its_key_is_kept() {
    let (settings, keys) = from_02();
    let f = fixture_with(settings, keys);
    f.hosts.refresh();
    assert_eq!(names(&f), ["192.168.1.20:8790"]);
    assert_eq!(f.hosts.status(OLD_ID), Some(HostStatus::PairAgain));
    assert!(f.links.kept.locked().is_empty() && f.hosts.connection(OLD_ID).is_none());
    assert!(f.keys.get(&format!("rent-host-{OLD_ID}")).unwrap().is_some());
}

#[test]
fn pairing_an_old_host_again_keeps_its_place() {
    let (settings, keys) = from_02();
    let f = fixture_with(settings, keys);
    f.probe.set('b', idle());
    f.hosts.add(&code('a'), None, None).unwrap();
    let paired = f.hosts.add(&code('b'), None, Some(OLD_ID)).unwrap();
    assert_eq!(paired.id, OLD_ID);
    assert_eq!(f.hosts.all().iter().map(|h| h.id == OLD_ID).collect::<Vec<_>>(), [true, false]);
    assert_eq!(f.hosts.connection(OLD_ID).unwrap().key, code('b').key);
    f.hosts.refresh();
    assert_eq!(names(&f)[0], "Apple M2, 8 GB"); // not its old address

    // The code turns out to be for a Mac that's already listed: one entry is left, not two.
    let (settings, keys) = from_02();
    let f = fixture_with(settings, keys);
    let a = f.hosts.add(&code('a'), None, None).unwrap();
    assert_eq!(f.hosts.add(&code('a'), None, Some(OLD_ID)).unwrap().id, a.id);
    assert_eq!(f.hosts.all().len(), 1);
}

#[test]
fn a_host_removed_during_a_refresh_stays_removed() {
    let probe = FakeProbe { delay: Duration::from_millis(200), ..FakeProbe::default() };
    let settings = Settings::in_memory(SettingsData::default());
    let f = unconnected(settings, Arc::default(), FakeLinks::default(), probe);
    f.hosts.connect();
    let a = f.hosts.add(&code('a'), None, None).unwrap();
    f.probe.set('a', idle());
    thread::scope(|s| {
        s.spawn(|| f.hosts.refresh());
        thread::sleep(Duration::from_millis(50));
        f.hosts.remove(&a.id);
    });
    assert!(f.hosts.status(&a.id).is_none() && f.hosts.all().is_empty());
}

#[test]
fn a_host_without_its_key_needs_pairing() {
    let f = new_fixture();
    let a = f.hosts.add(&code('a'), None, None).unwrap();
    f.keys.delete(&format!("rent-host-{}", a.id)).unwrap(); // e.g. deleted by hand in Keychain Access
    f.hosts.refresh();
    assert_eq!(f.hosts.status(&a.id), Some(HostStatus::BadKey));
}

#[test]
fn status_labels() {
    for (file, label, takes_jobs) in [
        ("info_idle.json", "Available", true),
        ("info_busy.json", "Busy with a job", false),
        ("info_battery.json", "On battery: not taking jobs", false), // no only_on_power: an older engine
        ("info_battery_allowed.json", "Available (on battery)", true),
        ("info_battery_low.json", "Battery low: not taking jobs", false),
    ] {
        let status = HostStatus::Online(host_info(file));
        assert_eq!((status.label(), status.can_take_jobs()), (label, takes_jobs), "{file}");
    }
    assert!(!host_info("info_battery_allowed.json").battery_low);
    for (status, label) in [
        (HostStatus::BadKey, "Key not accepted: pair again"),
        (HostStatus::PairAgain, "Pair again"),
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
    HttpProbe::default().status(&HostConnection { endpoint_id: code('a').endpoint_id, port, key: code('a').key })
}

const HEALTHY: (&str, u16, &str) = ("/v1/health", 200, "health.json");

#[test]
fn an_idle_host_is_online_and_the_key_goes_only_to_info() {
    let (port, asked) = serve(&[HEALTHY, ("/v1/info", 200, "info_idle.json")]);
    assert_eq!(probe(port), idle());
    let asked = asked.locked();
    assert!(asked[0].starts_with("GET /v1/health ") && !asked[0].contains("key-a"));
    assert!(asked[1].starts_with("GET /v1/info ") && asked[1].contains(&format!("Bearer {}", code('a').key)));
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
fn a_wrong_key_is_bad_key() {
    let (port, _) = serve(&[HEALTHY, ("/v1/info", 401, "error_unauthorized.json")]);
    assert_eq!(probe(port), HostStatus::BadKey);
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

// Following the list of Macs

fn free(_: &str) -> bool {
    false
}

#[test]
fn listed_macs_become_hosts_with_their_keys_in_the_keychain() {
    let f = new_fixture();
    f.probe.set('a', idle());
    f.hosts.follow(&[listed('a'), listed('b')], free);
    let ids: Vec<_> = f.hosts.all().iter().map(|h| h.endpoint_id.clone().unwrap()).collect();
    assert_eq!(ids, [code('a').endpoint_id, code('b').endpoint_id]);
    assert_eq!(f.links.kept.locked().len(), 2);
    let a = f.hosts.all()[0].clone();
    assert_eq!((a.listed, a.version.as_deref()), (true, Some("0.5.0")));
    assert_eq!(f.hosts.connection(&a.id).unwrap().key, code('a').key);
    f.hosts.refresh();
    assert_eq!(names(&f)[0], "Apple M2, 8 GB");
    assert!(!serde_json::to_string(&f.settings.get()).unwrap().contains("key-a"));
}

#[test]
fn a_new_key_is_followed_and_nothing_new_changes_nothing() {
    let f = new_fixture();
    f.hosts.follow(&[listed('a')], free);
    let before = f.settings.get();
    f.hosts.follow(&[listed('a')], free);
    assert_eq!(f.settings.get(), before);
    let mut new = listed('a');
    new.code.key = "new-key-0123456789abcdef".into();
    f.hosts.follow(&[new.clone()], free);
    assert_eq!(f.hosts.connection(&before.hosts[0].id).unwrap().key, new.code.key);
    assert_eq!(f.hosts.all().len(), 1);
}

#[test]
fn a_mac_thats_off_the_list_goes_and_returns_with_its_name() {
    let f = new_fixture();
    f.hosts.follow(&[listed('a')], free);
    let id = f.hosts.all()[0].id.clone();
    f.hosts.rename(&id, "Attic");
    f.hosts.follow(&[], |_| true); // one of our jobs is there
    assert_eq!(names(&f), ["Attic"]);
    f.hosts.follow(&[], free);
    assert!(f.hosts.all().is_empty() && f.hosts.connection(&id).is_none() && f.links.kept.locked().is_empty());
    f.hosts.follow(&[listed('a')], free);
    assert_eq!((names(&f), &f.hosts.all()[0].id), (vec!["Attic".to_string()], &id));
    // After a month away it's forgotten, with its key.
    f.hosts.follow(&[], free);
    f.settings.update(|s| s.hosts[0].away_since = Some(1.0));
    f.hosts.follow(&[], free);
    let account = format!("rent-host-{id}");
    assert!(f.settings.get().hosts.is_empty() && f.keys.get(&account).unwrap().is_none());
}

#[test]
fn a_host_paired_by_hand_stays_whatever_the_list_says() {
    let f = new_fixture();
    f.hosts.add(&code('a'), Some("Studio"), None).unwrap();
    f.hosts.follow(&[], free);
    f.hosts.follow(&[listed('a')], free);
    assert_eq!(f.hosts.all()[0].version.as_deref(), Some("0.5.0"));
    f.hosts.follow(&[], free);
    assert_eq!(names(&f), ["Studio"]);
    // And one that came by itself stays once its code was added.
    f.hosts.follow(&[listed('b')], free);
    f.hosts.add(&code('b'), Some("Attic"), None).unwrap();
    f.hosts.follow(&[], free);
    assert_eq!(names(&f), ["Studio", "Attic"]);
}
