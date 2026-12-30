//! Which Mac gets the job (SPEC-connections).

mod common;

use common::*;
use postlab_core::hosts::{HostInfo, HostStatus, SavedHost};
use postlab_core::pick::*;
use postlab_core::speeds::Speeds;
use postlab_core::words::MODELS;

fn mac(letter: char, status: HostStatus) -> Candidate {
    let host = SavedHost {
        id: letter.into(),
        name: Some(format!("Mac {letter}")),
        owner: "Asha".into(),
        endpoint_id: id(letter),
        ..SavedHost::default()
    };
    Candidate { host, status, holds_ours: false }
}

fn online(letter: char, change: impl FnOnce(&mut HostInfo)) -> Candidate {
    let mut info = host_info("info_idle.json");
    change(&mut info);
    mac(letter, HostStatus::Online(info))
}

fn unmeasured() -> Speeds {
    Speeds::new("/nonexistent".into())
}

const NEED: Need =
    Need { base_model: MODELS[0].id, version: "0.5.0", own_endpoint: None, taken: &[], not_on: &[], tokens: None };

#[test]
fn each_reason_a_mac_cant() {
    for (mac, cant) in [
        (online('a', |_| {}), None),
        (online('a', |i| i.version = "0.5.1".into()), Some(Cant::OtherVersion)),
        (online('a', |i| i.busy = true), Some(Cant::Busy)),
        (online('a', |i| i.on_battery = true), Some(Cant::OnBattery)),
        (online('a', |i| (i.on_battery, i.only_on_power) = (true, false)), None),
        (online('a', |i| i.battery_low = true), Some(Cant::LowBattery)),
        (online('a', |i| i.max_model_gb = 0.5), Some(Cant::TooSmall)),
        (mac('a', HostStatus::Offline), Some(Cant::Offline)),
    ] {
        assert_eq!(mac.cant(&NEED), cant);
        assert_eq!(best(&[mac], &NEED, &unmeasured()).is_some(), cant.is_none());
    }
    let ours = Candidate { holds_ours: true, ..online('a', |i| i.busy = true) };
    assert_eq!(ours.cant(&NEED), Some(Cant::HoldsYourJob));
    // A model that isn't on offer has no size we know: the Mac itself will say.
    assert_eq!(online('a', |i| i.max_model_gb = 0.5).cant(&Need { base_model: "unsloth/other", ..NEED }), None);
}

#[test]
fn the_most_memory_for_jobs_wins_and_never_this_mac() {
    let macs = [
        online('a', |i| i.max_model_gb = 6.0),
        online('b', |i| i.max_model_gb = 12.0),
        online('c', |i| i.max_model_gb = 12.0),
        online('d', |i| (i.max_model_gb, i.busy) = (48.0, true)),
    ];
    let picked = |need: &Need| best(&macs, need, &unmeasured()).map(|c| c.host.id.clone());
    assert_eq!(picked(&NEED).as_deref(), Some("b"));
    let own = id('b');
    assert_eq!(picked(&Need { own_endpoint: Some(&own), ..NEED }).as_deref(), Some("c"));
    assert!(best(&[], &NEED, &unmeasured()).is_none());
}

#[test]
fn a_mac_that_helps_with_a_run_is_free_for_any_other_but_an_idle_one_is_better() {
    let helps = |i: &mut HostInfo| (i.helping, i.max_model_gb) = (true, 48.0);
    let macs = [online('a', helps), online('b', |i| i.max_model_gb = 6.0)];
    let of = |found: Option<&Candidate>| found.map(|c| c.host.id.clone());
    assert_eq!(macs[0].cant(&NEED), None);
    assert_eq!(of(best(&macs, &NEED, &unmeasured())).as_deref(), Some("b"));
    assert_eq!(of(best(&macs[..1], &NEED, &unmeasured())).as_deref(), Some("a"));
    // It helps one run at a time.
    assert_eq!(of(to_help(&macs, &NEED, &unmeasured(), false)).as_deref(), Some("b"));
    assert!(to_help(&macs[..1], &NEED, &unmeasured(), false).is_none());
}

#[test]
fn only_a_macs_own_refusal_sends_a_job_on() {
    assert_eq!(Cant::refusal("busy"), Some(Cant::Busy));
    for code in ["invalid_dataset", "invalid_request", "http_error", "crashed", "stopped_by_host"] {
        assert_eq!(Cant::refusal(code), None, "{code}");
    }
    assert_eq!(online('a', |_| {}).why_not(Cant::Busy), "Asha's Mac a: busy with a job");
}

#[test]
fn the_fastest_by_its_own_measured_speed_and_the_others_by_their_memory() {
    let dir = TempDir::new();
    let speeds = Speeds::new(dir.join("speeds.json"));
    let macs = [
        online('a', |i| i.max_model_gb = 6.0),
        online('b', |i| i.max_model_gb = 12.0),
        online('c', |i| i.max_model_gb = 9.0),
    ];
    let model = MODELS[0].id;
    let picked = |speeds: &Speeds| best(&macs, &NEED, speeds).unwrap().host.id.clone();
    assert_eq!(picked(&speeds), "b");
    speeds.saw(&id('a'), model, 600.0, 1.0);
    assert_eq!(picked(&speeds), "b"); // 100 for each GB, so it's likely faster
    speeds.saw(&id('b'), model, 100.0, 1.0);
    assert_eq!(picked(&speeds), "a"); // it wasn't
    speeds.saw(&id('c'), "another model", 9000.0, 1.0);
    assert_eq!(picked(&speeds), "a");
    speeds.keep();
    assert_eq!(picked(&Speeds::new(dir.join("speeds.json"))), "a");
    // One odd step doesn't decide it.
    speeds.saw(&id('a'), model, 1.0, 1.0);
    assert_eq!(picked(&speeds), "a");
}

#[test]
fn where_the_run_is_over_first() {
    let qwen = |name: &str| MODELS.iter().find(|m| m.id.contains(name)).unwrap();
    let (small, big) = (qwen("Qwen3-0.6B"), qwen("Qwen3-1.7B"));
    let has = |i: &mut HostInfo| i.has_gb = [(big.id.to_owned(), big.weights_gb())].into();
    let macs = [online('a', |_| {}), online('b', has)];
    let dir = TempDir::new();
    let speeds = Speeds::new(dir.join("speeds.json"));
    // Known from another model: the first is 1.5 times as fast.
    speeds.saw(&id('a'), small.id, 300.0, 1.0);
    speeds.saw(&id('b'), small.id, 200.0, 1.0);
    let ratio = small.weights_gb() / big.weights_gb();
    assert!((speeds.of(&id('a'), big.id).unwrap() - 300.0 * ratio).abs() < 1e-6);
    let picked = |macs: &[Candidate], tokens: f64| {
        let need = Need { base_model: big.id, tokens: Some(tokens), ..NEED };
        best(macs, &need, &speeds).unwrap().host.id.clone()
    };
    assert_eq!(picked(&macs, 5_000.0), "b"); // before the other one has the model, it's over
    assert_eq!(picked(&macs, 500_000.0), "a");
    // It's likely to leave, and then some of it is done again.
    let leaves = [online('a', |i| i.stays = 0.1), online('b', |i| i.stays = 1.0)];
    assert_eq!(picked(&leaves, 500_000.0), "a"); // still faster
    speeds.saw(&id('b'), small.id, 600.0, 1.0);
    assert_eq!(picked(&leaves, 500_000.0), "b");
    // Nearly even: the one that did less for others lately.
    let even = [online('a', |i| i.helped_h = 9.0), online('b', |i| i.helped_h = 2.0)];
    speeds.saw(&id('a'), big.id, 101.0, 1.0);
    speeds.saw(&id('b'), big.id, 100.0, 1.0);
    assert_eq!(picked(&even, 500_000.0), "b");
}

#[test]
fn macs_with_other_runs_and_macs_that_said_no_are_left_out() {
    let macs = [online('a', |_| {}), online('b', |i| i.busy = true), online('c', |i| i.max_model_gb = 0.5)];
    let (taken, not_on) = ([id('a')], [id('b')]);
    let need = Need { taken: &taken, not_on: &not_on, ..NEED };
    let cant = macs.each_ref().map(|mac| mac.cant(&need).unwrap());
    assert_eq!(cant, [Cant::HasYourRun, Cant::SaidNo, Cant::TooSmall]);
    assert_eq!(cant.map(Cant::passes), [true, false, false]); // what a run waits for
}

#[test]
fn a_mac_with_little_room_can_help_with_a_part() {
    let macs = [online('a', |i| i.max_model_gb = 0.4), online('b', |i| (i.max_model_gb, i.busy) = (48.0, true))];
    assert!(to_help(&macs, &NEED, &unmeasured(), false).is_none());
    assert_eq!(to_help(&macs, &NEED, &unmeasured(), true).map(|c| c.host.id.clone()).as_deref(), Some("a"));
}

#[test]
fn a_mac_in_use_or_full_may_be_free_later() {
    let macs = [online('a', |i| i.available = false), online('b', |i| i.room_gb = 1.0), online('c', |_| {})];
    let cant = macs.each_ref().map(|mac| mac.cant(&NEED));
    assert_eq!(cant, [Some(Cant::NotNow), Some(Cant::TooFull), None]);
    assert!(cant.iter().flatten().all(|cant| cant.passes()));
    assert!(macs[1].cant_take_part(&NEED).is_none()); // what's free is enough for some layers
    assert_eq!(macs[0].status.label(), "Not available");
}
