//! The real IOKit pieces, checked against `pmset`.
#![cfg(target_os = "macos")]

use std::process::Command;

use postlab_core::keyfile;
use postlab_core::platform::{SystemPower, SystemSleep, charge_percent, chip, device_name, memory_gb, power_state};
use postlab_core::power::{PowerSource, PowerState, SleepBlocker};

fn pmset(what: &str) -> String {
    let out = Command::new("/usr/bin/pmset").args(["-g", what]).output().unwrap();
    String::from_utf8(out.stdout).unwrap()
}

#[test]
fn the_providing_power_type_gives_the_state() {
    assert_eq!(power_state(Some("Battery Power")), PowerState::Battery);
    assert_eq!(power_state(Some("AC Power")), PowerState::Ac);
    assert_eq!(power_state(None), PowerState::Ac);
}

#[test]
fn the_charge_is_a_share_of_the_full_battery() {
    assert_eq!(charge_percent(Some(64), Some(100)), Some(64));
    assert_eq!(charge_percent(Some(2_000), Some(4_000)), Some(50));
    assert_eq!(charge_percent(Some(5), Some(0)), None);
    assert_eq!(charge_percent(None, None), None);
}

#[test]
fn power_and_charge_agree_with_pmset() {
    let out = pmset("batt");
    let on_battery = out.contains("'Battery Power'");
    assert_eq!(SystemPower.state(), if on_battery { PowerState::Battery } else { PowerState::Ac });
    let percent: Option<u32> = out.split("%;").next().filter(|_| out.contains("%;")).map(|before| {
        let digits = before.rsplit(|c: char| !c.is_ascii_digit()).next().unwrap();
        digits.parse().unwrap()
    });
    assert_eq!(SystemPower.has_battery(), percent.is_some());
    match (SystemPower.battery_percent(), percent) {
        // A percent can tick over between the two reads.
        (Some(ours), Some(theirs)) => assert!(ours.abs_diff(theirs) <= 1, "{ours} {theirs}"),
        (ours, theirs) => assert_eq!(ours, theirs),
    }
}

#[test]
fn the_mac_is_kept_awake_only_while_asked() {
    let name = format!("PostLab test {}", keyfile::uuid());
    let sleep = SystemSleep::new(&name);
    sleep.begin();
    sleep.begin(); // still one
    let held = pmset("assertions");
    assert_eq!(held.matches(&name).count(), 1);
    assert!(held.contains(&format!("PreventUserIdleSystemSleep named: \"{name}\"")));
    sleep.end();
    assert!(!pmset("assertions").contains(&name));
}

/// The real thing needs a lid; this is that the system takes us on, and what each message means.
#[test]
fn sleep_and_wake_are_heard_of() {
    use postlab_core::platform::{SleepNews, sleep_news};
    assert_eq!(sleep_news(0xE000_0270), Some(SleepNews::MayIt));
    assert_eq!(sleep_news(0xE000_0280), Some(SleepNews::Sleeps));
    assert_eq!(sleep_news(0xE000_0290), None); // it stays awake after all
    assert_eq!(sleep_news(0xE000_0320), None); // waking, still without a network
    assert_eq!(sleep_news(0xE000_0300), Some(SleepNews::Awake));
    assert!(postlab_core::platform::watch_sleep(Box::new(|_| {})));
}

#[test]
fn this_mac_reports_a_chip_and_memory() {
    assert!(chip().starts_with("Apple"), "{}", chip());
    let scutil = Command::new("/usr/sbin/scutil").args(["--get", "ComputerName"]).output().unwrap();
    assert_eq!(device_name(), Some(String::from_utf8(scutil.stdout).unwrap().trim_end().to_string()));
    assert!(memory_gb() >= 4.0); // a cloud Mac has 7, a virtual one 4
}
