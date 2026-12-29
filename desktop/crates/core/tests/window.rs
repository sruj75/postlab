mod common;

use common::*;
use plist::{Dictionary, Value};
use postlab_core::carryover;
use postlab_core::settings::{Page, Settings, SettingsData};
use postlab_core::window::{Screen, quit_warning};

#[test]
fn the_first_screen_follows_setup() {
    assert_eq!(Screen::new(false, true), Screen::Welcome);
    assert_eq!(Screen::new(false, false), Screen::Welcome);
    assert_eq!(Screen::new(true, false), Screen::Setup); // also after an update
    assert_eq!(Screen::new(true, true), Screen::Home);
}

#[test]
fn quitting_asks_only_when_a_job_would_be_lost() {
    assert_eq!(quit_warning(false, false, false), None);
    assert!(quit_warning(true, false, false).unwrap().contains("friend's job"));
    let mine = quit_warning(false, true, false).unwrap();
    // Not that its host stays busy: PostLab closes what it left there (SPEC-app-rent).
    assert!(mine.contains("Your fine-tune") && !mine.contains("30 minutes"));
    assert!(quit_warning(false, true, true).unwrap().contains("start again from the last state"));
    assert!(quit_warning(true, true, false).unwrap().contains("friend's job"));
}

#[test]
fn the_last_page_is_remembered() {
    assert_eq!(serde_json::from_str::<Page>(r#""hosts""#).unwrap(), Page::Connections); // as 0.5 called it
    let dir = TempDir::new();
    let open = || Settings::open(dir.join("settings.json"), SettingsData::default);
    assert!(!open().get().started && open().get().page == Page::Connections);
    open().update(|s| (s.started, s.page) = (true, Page::Share));
    assert!(open().get().started && open().get().page == Page::Share);
}

/// The settings after a first launch with these old preferences.
fn carried(old: &[(&str, Value)]) -> SettingsData {
    let dir = TempDir::new();
    let path = dir.join("old.plist");
    let old: Dictionary = old.iter().map(|(key, value)| (key.to_string(), value.clone())).collect();
    Value::Dictionary(old).to_file_binary(&path).unwrap();
    let before = std::fs::read(&path).unwrap();
    let settings = carryover::read(&path);
    assert_eq!(std::fs::read(&path).unwrap(), before); // so going back works
    settings
}

#[test]
fn old_settings_and_hosts_carry_over() {
    let hosts = br#"[
        {"id":"5B0E7E0C-0B0F-4B43-8E0B-0C5B7B0A1D11","endpointID":"ab12","name":"Studio","addedAt":788000000.5},
        {"id":"6C1F8F1D-1C1F-4C54-9F1C-1D6C8C1B2E22","host":"100.64.0.1","port":8790,"addedAt":788000000},
        {"name":"unreadable"}
    ]"#;
    let settings = carried(&[
        ("started", true.into()),
        ("section", "newJob".into()),
        ("host.memoryCapPercent", 60.into()),
        ("host.onlyOnPower", false.into()),
        ("host.lidNoticeShown", true.into()),
        ("rent.hosts", Value::Data(hosts.to_vec())),
    ]);
    assert!(settings.started && settings.lid_notice_shown && !settings.only_on_power && !settings.advanced);
    assert_eq!((settings.page, settings.memory_cap_percent()), (Page::NewJob, 60));
    let [studio, old] = &settings.hosts[..] else { panic!("{:?}", settings.hosts) };
    // The ID names the key in the Keychain, so it must stay exactly the same.
    assert_eq!(studio.id, "5B0E7E0C-0B0F-4B43-8E0B-0C5B7B0A1D11");
    assert_eq!((studio.endpoint_id.as_deref(), studio.name.as_deref()), (Some("ab12"), Some("Studio")));
    assert_eq!((old.id.as_str(), &old.endpoint_id), ("6C1F8F1D-1C1F-4C54-9F1C-1D6C8C1B2E22", &None)); // paired in 0.2
}

#[test]
fn a_mac_that_chose_a_mode_skips_the_question() {
    for (mode, page) in [("host", Page::Share), ("rent", Page::Connections)] {
        let settings = carried(&[("mode", mode.into())]);
        assert!(settings.started && settings.page == page, "{mode}");
        let settings = carried(&[("mode", mode.into()), ("section", "jobs".into())]);
        assert_eq!(settings.page, Page::Jobs); // the last page wins
    }
}

#[test]
fn odd_or_missing_preferences_are_a_new_install() {
    let dir = TempDir::new();
    assert_eq!(carryover::read(&dir.join("missing.plist")), SettingsData::default());
    std::fs::write(dir.join("broken.plist"), "bplist00 nonsense").unwrap();
    assert_eq!(carryover::read(&dir.join("broken.plist")), SettingsData::default());
    assert_eq!(carried(&[("section", "bogus".into()), ("rent.hosts", "bogus".into())]), SettingsData::default());
    assert_eq!(carried(&[("host.memoryCapPercent", 200.into())]).memory_cap_percent(), 90);
}
