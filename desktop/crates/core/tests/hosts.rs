mod common;

use std::collections::{BTreeMap, BTreeSet, HashMap};
use std::sync::{Arc, Mutex};

use base64::Engine;
use base64::engine::general_purpose::URL_SAFE_NO_PAD as BASE64;
use common::*;
use postlab_core::connections::TheirMac;
use postlab_core::hosts::*;
use postlab_core::identity::{Id, Key};
use postlab_core::settings::{Settings, SettingsData};
use postlab_core::sync::LockExt;

/// Gives every host it's asked to keep a port, and knows how Macs are doing by what they're known by.
#[derive(Default)]
struct FakeLinks {
    kept: Mutex<BTreeSet<String>>,
    ports: Mutex<BTreeMap<String, u16>>,
    states: Mutex<HashMap<Id, HostInfo>>,
}

impl HostLinks for FakeLinks {
    fn keep(&self, ids: BTreeSet<String>) {
        *self.kept.locked() = ids.clone();
        let mut ports = self.ports.locked();
        for id in ids {
            let next = 50_001 + ports.len() as u16;
            ports.entry(id).or_insert(next);
        }
    }
    fn port(&self, id: &str) -> Option<u16> {
        self.ports.locked().get(id).copied()
    }
    fn path(&self, mac: &Id) -> Option<HostPath> {
        self.states.locked().get(mac).map(|_| HostPath { kind: Some(PathKind::Direct), rtt_ms: None })
    }
    fn state(&self, mac: &Id) -> Option<HostInfo> {
        self.states.locked().get(mac).cloned()
    }
}

struct Fixture {
    hosts: Hosts,
    settings: Settings,
    links: Arc<FakeLinks>,
}

fn fixture_with(settings: Settings) -> Fixture {
    let links = Arc::<FakeLinks>::default();
    let hosts = Hosts::new(settings.clone(), links.clone(), unwatched());
    Fixture { hosts, settings, links }
}

fn new_fixture() -> Fixture {
    fixture_with(Settings::in_memory(SettingsData::default()))
}

impl Fixture {
    /// This Mac says so. None: it's gone, or not shared.
    fn says(&self, letter: char, info: Option<HostInfo>) {
        let mac = mac(letter).uses;
        match info {
            Some(info) => self.links.states.locked().insert(mac, info),
            None => self.links.states.locked().remove(&mac),
        };
    }

    fn is_idle(&self, letter: char) {
        self.says(letter, Some(host_info("info_idle.json")));
    }
}

fn names(f: &Fixture) -> Vec<String> {
    f.hosts.all().iter().map(SavedHost::display_name).collect()
}

/// a is called Air, and every other one Mini.
fn mac(letter: char) -> TheirMac {
    let name = if letter == 'a' { "Air" } else { "Mini" };
    let uses = Key::of(&BASE64.encode([letter as u8; 32])).unwrap().id();
    TheirMac { id: id(letter).parse().unwrap(), uses, name: name.into() }
}

/// I'm connected with whoever has these.
fn follow(f: &Fixture, letters: &str) -> Vec<SavedHost> {
    f.hosts.follow_connections(&letters.chars().map(mac).collect::<Vec<_>>());
    f.hosts.all()
}

#[test]
fn a_connections_macs_are_hosts_also_after_a_restart() {
    let dir = TempDir::new();
    let open = || Settings::open(dir.join("settings.json"));
    let f = fixture_with(open());
    f.is_idle('a');
    let hosts = follow(&f, "ab");
    assert_eq!(f.links.kept.locked().len(), 2);
    f.hosts.look();
    assert_eq!(names(&f), ["Air", "Mini"]);
    let kinds = |f: &Fixture| f.hosts.all().into_iter().map(|host| host.kind).collect::<Vec<_>>();
    assert_eq!(kinds(&f), [Some("Apple M2, 8 GB".into()), None]);
    let connection = f.hosts.connection(&hosts[0].id).unwrap();
    assert_eq!((&connection.endpoint_id, connection.base_url()), (&id('a'), "http://127.0.0.1:50001".into()));
    assert!(!format!("{connection:?}").contains(&connection.key));
    let again = fixture_with(open());
    assert_eq!((names(&again), kinds(&again)), (names(&f), kinds(&f)));
    // Nothing new changes nothing.
    let before = again.settings.get();
    follow(&again, "ab");
    assert_eq!(again.settings.get(), before);
}

#[test]
fn a_mac_goes_with_its_connection_and_returns_as_it_was() {
    let f = new_fixture();
    f.is_idle('a');
    let a = follow(&f, "ab")[0].clone();
    f.hosts.look();
    follow(&f, "b");
    assert_eq!(*f.links.kept.locked(), [id('b')].into());
    assert!(f.hosts.status(&a.id).is_none() && f.hosts.connection(&a.id).is_none() && names(&f) == ["Mini"]);
    let back = follow(&f, "ab").into_iter().find(|h| h.id == a.id).unwrap();
    assert_eq!((back.display_name(), back.kind.as_deref()), ("Air".into(), Some("Apple M2, 8 GB")));
    // After a month away it's forgotten.
    follow(&f, "b");
    f.settings.update(|s| s.hosts.iter_mut().filter(|h| h.id == a.id).for_each(|h| h.away_since = Some(1.0)));
    follow(&f, "b");
    assert_eq!(f.settings.get().hosts.len(), 1);
}

#[test]
fn two_called_the_same_are_told_apart_by_what_they_are() {
    let f = new_fixture();
    "abc".chars().for_each(|letter| f.is_idle(letter));
    follow(&f, "ab");
    f.hosts.look();
    assert_eq!(names(&f), ["Air", "Mini"]);
    follow(&f, "abc");
    assert_eq!(names(&f), ["Air", "Mini (Apple M2, 8 GB)", "Mini"]); // it hasn't said what it is
    f.hosts.look();
    assert_eq!(names(&f), ["Air", "Mini (Apple M2, 8 GB)", "Mini (Apple M2, 8 GB)"]);
    follow(&f, "ab");
    assert_eq!(names(&f), ["Air", "Mini"]);
}

#[test]
fn how_a_mac_is_doing_is_what_it_last_said() {
    let f = new_fixture();
    let hosts = follow(&f, "ab");
    let status = |at: usize| f.hosts.status(&hosts[at].id).unwrap();
    assert_eq!((status(0), status(1)), (HostStatus::Offline, HostStatus::Offline));
    f.says('a', Some(host_info("info_busy.json")));
    assert_eq!((status(0).label(), status(1).label()), ("Training", "Offline"));
    assert!(f.hosts.path(&hosts[0].id).is_some() && f.hosts.path(&hosts[1].id).is_none());
    f.is_idle('a');
    assert!(status(0).can_take_jobs());
    f.says('a', None);
    assert_eq!(status(0), HostStatus::Offline);
    f.is_idle('a');
    follow(&f, "b"); // it may still say so, but it's nobody's I'm connected with
    assert_eq!(f.hosts.status(&hosts[0].id), None);
}

#[test]
fn a_mac_says_when_it_was_last_there() {
    let f = new_fixture();
    follow(&f, "a");
    let seen = || f.hosts.all()[0].seen;
    let set = |ago: f64| f.settings.update(|s| s.hosts[0].seen = Some(s.hosts[0].seen.unwrap() - ago));
    assert!(!f.hosts.look() && seen().is_none());
    f.is_idle('a');
    assert!(f.hosts.look(), "it has come online");
    let first = seen().unwrap();
    assert!(!f.hosts.look(), "and that's no news");
    set(60.0);
    f.hosts.look();
    assert_eq!(seen(), Some(first - 60.0), "it isn't saved all the time");
    set(7200.0);
    f.hosts.look();
    assert!(seen().unwrap() >= first);
    set(60.0);
    f.says('a', None);
    assert!(!f.hosts.look() && seen().unwrap() >= first, "it was there until now");
    set(60.0);
    f.hosts.look();
    assert!(seen().unwrap() < first);
}

#[test]
fn status_labels() {
    for (file, label, takes_jobs) in [
        ("info_idle.json", "Idle", true),
        ("info_busy.json", "Training", false),
        ("info_battery.json", "On battery", false),
        ("info_battery_allowed.json", "Idle (on battery)", true),
        ("info_battery_low.json", "Battery low", false),
    ] {
        let status = HostStatus::Online(host_info(file));
        assert_eq!((status.label(), status.can_take_jobs()), (label, takes_jobs), "{file}");
    }
    assert!(!host_info("info_battery_allowed.json").battery_low);
    assert_eq!((HostStatus::Offline.label(), HostStatus::Offline.can_take_jobs()), ("Offline", false));
}

#[test]
fn settings_that_cant_be_read_are_kept_beside_the_new_ones() {
    let dir = TempDir::new();
    let file = dir.join("settings.json");
    std::fs::write(&file, "{not json").unwrap();
    let settings = Settings::open(file.clone());
    let data = settings.get();
    assert!(data.started && !data.sharing); // it may have been turned off
    settings.update(|s| s.sharing = true);
    assert_eq!(std::fs::read_to_string(dir.join("settings.json.broken")).unwrap(), "{not json");
    assert!(Settings::open(file.clone()).get().sharing);
    // Fields a newer or older PostLab doesn't have fall back to their defaults.
    std::fs::write(&file, r#"{"started":true,"new":1,"memory_cap_percent":200}"#).unwrap();
    let data = Settings::open(file).get();
    assert!(data.started && data.only_on_power && data.memory_cap_percent() == 90);
}
