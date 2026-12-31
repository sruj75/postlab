//! Sharing this Mac against a fake engine (SPEC-app-host).

mod common;

use std::io::{BufRead, BufReader, Write};
use std::net::TcpListener;
use std::sync::Arc;
use std::sync::atomic::{AtomicU32, Ordering};
use std::thread;
use std::time::{Duration, Instant};

use common::*;
use postlab_core::habits::Habits;
use postlab_core::power::PowerState;
use postlab_core::process::ProcessRunner;
use postlab_core::secrets::{MemorySecrets, Secrets};
use postlab_core::settings::Settings;
use postlab_core::sharing::{
    EngineClient, ForConnections, Icon, LocalEngine, Offer, Parts, People, Reach, Sharing, Snapshot, Status, StopReason,
};

/// A Mac with 16 GB that shares itself through a fake engine.
struct Mac {
    sharing: Sharing,
    runner: ProcessRunner,
    settings: Settings,
    keys: Arc<MemorySecrets>,
    client: Arc<FakeEngine>,
    power: Arc<FakePower>,
    sleep: Arc<FakeSleep>,
    spare: Arc<FakeSpare>,
    /// How often the interface was told to redraw.
    changes: Arc<AtomicU32>,
    dir: TempDir,
}

fn plugged_in() -> Arc<FakePower> {
    FakePower::new(PowerState::Ac, Some(100))
}

impl Mac {
    fn new(env: &[(&str, &str)]) -> Self {
        Self::with(env, plugged_in())
    }

    fn with(env: &[(&str, &str)], power: Arc<FakePower>) -> Self {
        Self::build(env, power, Arc::default(), Duration::from_secs(15))
    }

    fn build(env: &[(&str, &str)], power: Arc<FakePower>, keys: Arc<MemorySecrets>, offline_after: Duration) -> Self {
        let dir = TempDir::new();
        let helpers = fake_helpers(&dir, env);
        let runner = helpers.runner.clone();
        let settings = Settings::open(dir.join("settings.json"));
        let (client, sleep, changes) =
            (Arc::<FakeEngine>::default(), Arc::<FakeSleep>::default(), Arc::new(AtomicU32::new(0)));
        let (counted, spare) = (changes.clone(), Arc::<FakeSpare>::default());
        let sharing = Sharing::new(Parts {
            helpers,
            keys: keys.clone(),
            settings: settings.clone(),
            memory_gb: 16.0,
            client: client.clone(),
            power: power.clone(),
            sleep: sleep.clone(),
            spare: spare.clone(),
            habits: Habits::new(dir.join("habits.json")),
            look_every: Duration::from_millis(50),
            offline_after,
            connections: ForConnections { people: Arc::new(People::new) },
            changed: Arc::new(move || {
                counted.fetch_add(1, Ordering::SeqCst);
            }),
        });
        Self { sharing, runner, settings, keys, client, power, sleep, spare, changes, dir }
    }

    fn now(&self) -> Snapshot {
        self.sharing.snapshot()
    }

    fn wait(&self, what: &str, condition: impl Fn(&Snapshot) -> bool) {
        wait_until(what, || condition(&self.now()));
    }

    fn wait_for(&self, status: Status) {
        wait_until(&format!("{status:?}"), || self.now().status == status);
    }

    fn turn_on(&self, until: Status) {
        self.sharing.set_on(true);
        self.wait_for(until);
    }

    fn key(&self) -> String {
        self.keys.get("host-key").unwrap().unwrap()
    }

    fn turn_off(&self) {
        self.sharing.set_on(false);
        wait_until("nothing is left running", || self.now().status == Status::Off && self.runner.pids().is_empty());
    }
}

impl Drop for Mac {
    fn drop(&mut self) {
        self.runner.stop_all(Duration::from_millis(500));
    }
}

const JOB: (&str, &str) = ("FAKE_ENGINE_JOB", "1");
const JOB_END: (&str, &str) = ("FAKE_ENGINE_JOB_END", "1");

// The engine

#[test]
fn turning_on_starts_the_engine_with_the_settings() {
    let mac = Mac::new(&[]);
    mac.settings.update(|s| s.memory_cap_percent = 50);
    mac.turn_on(Status::Available);
    let args = recorded(&mac.dir, ".engine");
    assert!(args.contains("--port 8790"));
    assert!(args.contains("--max-model-gb 8.0")); // 50% of 16 GB
    assert!(args.contains("--only-on-power"));
    // The key is made once, kept in the key store, and reaches the engine only via the file.
    let key = mac.key();
    assert!(key.len() >= 43 && !args.contains(&key));
    assert_eq!(recorded(&mac.dir, ".engine-key"), key);
    // So is its identity: 32 bytes, as Python's read_identity expects them.
    let identity = mac.keys.get("host-identity").unwrap().unwrap();
    assert!(identity.len() == 43 && identity != key && !args.contains(&identity));
    assert_eq!(recorded(&mac.dir, ".engine-identity"), identity);
    assert!(mac.changes.load(Ordering::SeqCst) > 0);
    mac.turn_off();
}

#[test]
fn power_only_off_leaves_its_flag_out() {
    let mac = Mac::new(&[]);
    mac.settings.update(|s| s.only_on_power = false);
    mac.turn_on(Status::Available);
    let args = recorded(&mac.dir, ".engine");
    assert!(args.contains("--max-model-gb 12.0")); // the 75% default
    assert!(!args.contains("--only-on-power"));
}

#[test]
fn the_key_is_reused_across_restarts() {
    let mac = Mac::new(&[]);
    mac.keys.set("host-key", "existing-key-0123456789").unwrap();
    mac.turn_on(Status::Available);
    assert_eq!(mac.key(), "existing-key-0123456789");
    assert_eq!(recorded(&mac.dir, ".engine-key"), "existing-key-0123456789");
}

#[test]
fn an_engine_crash_shows_an_error() {
    let mac = Mac::new(&[("FAKE_ENGINE_DIE", "1")]);
    mac.sharing.set_on(true);
    mac.wait_for(Status::Error("The engine stopped (exit code 3): Segmentation fault".into()));
    assert!(!mac.now().on);
}

#[test]
fn an_engine_that_cannot_start_shows_its_last_line() {
    let mac = Mac::new(&[("FAKE_ENGINE_FAIL", "1")]);
    mac.sharing.set_on(true);
    // Only the last line: a traceback's opening lines mean nothing in a menu.
    let why = "The engine stopped (exit code 1): ModuleNotFoundError: No module named 'torch'";
    mac.wait_for(Status::Error(why.into()));
}

// The job

#[test]
fn the_current_job_comes_from_engine_lines() {
    let mac = Mac::new(&[JOB]);
    mac.sharing.set_on(true);
    mac.wait("step 2", |s| s.job.as_ref().is_some_and(|j| j.step == 2));
    let now = mac.now();
    let job = now.job.unwrap();
    assert_eq!(now.status, Status::Training);
    assert_eq!(job.session_id, "s_abc123");
    assert_eq!(job.base_model, "unsloth/Qwen2.5-0.5B-Instruct-bnb-4bit");
    assert_eq!((job.tokens, job.loss, job.memory_gb), (1600, Some(3.3), 1.3));
}

#[test]
fn a_session_ending_goes_back_to_available() {
    let mac = Mac::new(&[JOB, JOB_END]);
    mac.turn_on(Status::Training);
    mac.wait_for(Status::Available);
    assert_eq!(mac.now().job, None);
}

/// The renter's Finish frees this Mac. Until then the owner should know it isn't working any more.
#[test]
fn a_trained_job_only_waits_for_the_friend() {
    let mac = Mac::new(&[JOB, ("FAKE_ENGINE_JOB_DONE", "1")]);
    mac.turn_on(Status::Trained);
    assert!(mac.now().job.is_some_and(|job| job.trained && job.step == 2));
    assert!(mac.sleep.held()); // the friend may still be downloading it
    std::fs::write(mac.dir.join("args.more"), "").unwrap(); // a script that trains on
    mac.wait("step 3", |s| s.job.as_ref().is_some_and(|job| job.step == 3));
    assert_eq!(mac.now().status, Status::Training);
}

#[test]
fn stop_job_ends_the_session_with_the_host_key() {
    let mac = Mac::new(&[JOB]);
    mac.turn_on(Status::Training);
    mac.sharing.stop_job();
    let expected = ("s_abc123".into(), mac.key(), 8790, StopReason::StoppedByHost);
    assert_eq!(*mac.client.deleted.lock().unwrap(), [expected]);
}

#[test]
fn a_failed_stops_notice_goes_when_the_job_ends() {
    let mac = Mac::new(&[JOB, JOB_END, ("FAKE_ENGINE_JOB_END_DELAY", "0.5")]);
    *mac.client.failure.lock().unwrap() = Some("timed out".into());
    mac.turn_on(Status::Training);
    mac.sharing.stop_job();
    assert_eq!(mac.now().notice.as_deref(), Some("Couldn't stop the job: timed out"));
    mac.wait("the job ended", |s| s.job.is_none());
    assert_eq!(mac.now().notice, None);
}

#[test]
fn turning_off_ends_the_session_and_leaves_nothing() {
    let mac = Mac::new(&[JOB]);
    mac.turn_on(Status::Training);
    mac.turn_off();
    assert_eq!(mac.client.reasons(), [StopReason::StoppedByHost]);
    assert_eq!(mac.now().job, None);
    let left: Vec<_> = std::fs::read_dir(mac.dir.join("run")).unwrap().collect();
    assert!(left.is_empty(), "key files left: {left:?}");
}

#[test]
fn stopping_tells_the_engine_why() {
    let listener = TcpListener::bind("127.0.0.1:0").unwrap();
    let port = listener.local_addr().unwrap().port();
    let engine = thread::spawn(move || {
        ["200 OK", "410 Gone", "500 Internal Server Error"].map(|status| {
            let (mut stream, _) = listener.accept().unwrap();
            let lines = BufReader::new(stream.try_clone().unwrap()).lines().map(Result::unwrap);
            let request: Vec<String> = lines.take_while(|l| !l.is_empty()).collect();
            write!(stream, "HTTP/1.1 {status}\r\nContent-Length: 0\r\nConnection: close\r\n\r\n").unwrap();
            request
        })
    });
    let key = "k-0123456789abcdef";
    let stop = |reason| LocalEngine.delete_session("s_abc123", key, port, reason);
    assert_eq!(stop(StopReason::StoppedByHost), Ok(()));
    assert_eq!(stop(StopReason::OnBattery), Ok(())); // it had already ended
    assert_eq!(stop(StopReason::LowBattery), Err("the engine answered with an error (500)".into()));
    let requests = engine.join().unwrap();
    for (request, reason) in requests.iter().zip(["stopped_by_host", "on_battery", "low_battery"]) {
        assert_eq!(request[0], format!("DELETE /v1/sessions/s_abc123?reason={reason} HTTP/1.1"));
        assert!(request.iter().any(|l| l.eq_ignore_ascii_case(&format!("authorization: Bearer {key}"))));
    }
    // A session ID can't smuggle in a path or a query.
    for odd in ["../x", "a?b", "a/b", "", "a b"] {
        assert!(LocalEngine.delete_session(odd, key, port, StopReason::StoppedByHost).is_err());
    }
}

/// Connections know this Mac by it.
#[test]
fn its_id_stays_the_same_for_good() {
    let keys = Arc::<MemorySecrets>::default();
    let start = || {
        let mac = Mac::build(&[], plugged_in(), keys.clone(), Duration::from_secs(15));
        assert!(mac.now().endpoint_id.is_none() && mac.now().reach.is_none());
        mac.sharing.set_on(true);
        mac.wait("an ID", |s| s.endpoint_id.is_some());
        mac
    };
    let mac = start();
    let identity = recorded(&mac.dir, ".engine-identity");
    mac.turn_off();
    assert!(mac.now().endpoint_id.is_none() && mac.now().reach.is_none());
    let again = start(); // PostLab was quit and opened again
    assert_eq!(recorded(&again.dir, ".engine-identity"), identity);
}

#[test]
fn sharing_says_whether_a_friend_can_reach_this_mac() {
    let mac = Mac::build(&[("FAKE_ENGINE_WIFI", "1")], plugged_in(), Arc::default(), Duration::from_millis(500));
    let wifi_off = mac.dir.join("args.wifi");
    let wait_for = |reach| mac.wait(&format!("{reach:?}"), |s| s.reach == Some(reach));
    mac.sharing.set_on(true);
    wait_for(Reach::Reachable);
    std::fs::write(&wifi_off, "").unwrap();
    wait_for(Reach::Connecting); // changing networks takes a moment: not an alarm yet
    wait_for(Reach::Offline);
    assert_eq!(mac.now().status, Status::NoInternet);
    std::fs::remove_file(&wifi_off).unwrap();
    wait_for(Reach::Reachable);
}

#[test]
fn an_engine_that_never_gets_online_is_offline() {
    let mac = Mac::build(&[("FAKE_ENGINE_OFFLINE", "1")], plugged_in(), Arc::default(), Duration::from_millis(200));
    mac.sharing.set_on(true);
    mac.wait("offline", |s| s.reach == Some(Reach::Offline));
    // It said "Ready for a job" right above "nobody can reach this Mac".
    assert_eq!(mac.sharing.snapshot().status.title(), "No internet connection");
    assert!(mac.now().endpoint_id.is_some());
}

#[test]
fn its_ready_only_once_others_can_find_it() {
    let mac = Mac::new(&[("FAKE_ENGINE_ID_LATER", "1")]);
    mac.sharing.set_on(true);
    mac.wait("the engine answers", |s| s.reach == Some(Reach::Connecting));
    assert_eq!((mac.now().status, mac.sharing.for_own_runs()), (Status::Starting, None));
    std::fs::write(mac.dir.join("args.id"), "").unwrap();
    mac.wait_for(Status::Available);
    assert!(mac.sharing.for_own_runs().is_some());
}

// Keep awake

#[test]
fn the_mac_is_kept_awake_only_during_a_job() {
    let mac = Mac::new(&[JOB, JOB_END]);
    mac.turn_on(Status::Training);
    assert!(mac.sleep.held());
    mac.wait_for(Status::Available);
    assert_eq!(*mac.sleep.0.lock().unwrap(), (false, 1)); // taken once per job, not once per step
}

#[test]
fn turning_off_mid_job_lets_the_mac_sleep() {
    let mac = Mac::new(&[JOB]);
    mac.turn_on(Status::Training);
    mac.turn_off();
    assert!(!mac.sleep.held());
}

#[test]
fn an_engine_crash_mid_job_lets_the_mac_sleep() {
    let mac = Mac::new(&[JOB, ("FAKE_ENGINE_JOB_CRASH", "1")]);
    mac.turn_on(Status::Training);
    assert!(mac.sleep.held());
    mac.wait("an error", |s| matches!(s.status, Status::Error(_)));
    assert!(!mac.sleep.held() && mac.now().job.is_none());
}

// Battery

#[test]
fn battery_pauses_and_power_resumes() {
    let mac = Mac::new(&[]);
    mac.turn_on(Status::Available);
    mac.power.set(PowerState::Battery, 100);
    assert_eq!(mac.now().status, Status::Paused);
    assert!(mac.now().on); // still sharing: the switch stays on
    mac.power.set(PowerState::Ac, 100);
    assert_eq!(mac.now().status, Status::Available);
}

#[test]
fn starting_on_battery_is_paused_right_away() {
    Mac::with(&[], FakePower::new(PowerState::Battery, Some(100))).turn_on(Status::Paused);
}

#[test]
fn battery_doesnt_matter_when_power_only_is_off() {
    let mac = Mac::new(&[JOB]);
    mac.settings.update(|s| s.only_on_power = false);
    mac.turn_on(Status::Training);
    mac.power.set(PowerState::Battery, 100);
    thread::sleep(Duration::from_millis(100));
    assert_eq!(mac.now().status, Status::Training);
    assert_eq!(mac.client.reasons(), []);
}

#[test]
fn unplugging_mid_job_stops_it_once_per_unplug() {
    let mac = Mac::new(&[JOB]);
    mac.turn_on(Status::Training);
    mac.power.set(PowerState::Battery, 100);
    mac.power.set(PowerState::Battery, 100); // repeated notifications stop it once
    wait_until("it's stopped", || !mac.client.reasons().is_empty());
    thread::sleep(Duration::from_millis(100));
    assert_eq!(mac.client.reasons(), [StopReason::OnBattery]);
    mac.power.set(PowerState::Ac, 100);
    mac.power.set(PowerState::Battery, 100); // the first stop may have failed: this one is sent too
    wait_until("it's stopped again", || mac.client.reasons() == [StopReason::OnBattery; 2]);
}

/// The engine took the job while plugged in, then the cord went before the model had loaded.
#[test]
fn unplugged_while_the_model_loads_pauses_the_job_once_it_starts() {
    let mac = Mac::new(&[("FAKE_ENGINE_JOB_AFTER_UNPLUG", "1")]);
    mac.sharing.set_on(true);
    mac.wait("it's loading", |s| s.loading);
    mac.power.set(PowerState::Battery, 100);
    assert_eq!(mac.client.reasons(), []); // there's no job to pause yet
    std::fs::write(mac.dir.join("args.loaded"), "").unwrap();
    wait_until("it's paused", || mac.client.reasons() == [StopReason::OnBattery]);
}

/// Sharing on battery, allowed to.
fn on_battery(env: &[(&str, &str)], percent: Option<u32>) -> Mac {
    let mac = Mac::with(env, FakePower::new(PowerState::Battery, percent));
    mac.settings.update(|s| s.only_on_power = false);
    mac
}

#[test]
fn a_job_on_battery_stops_at_30_percent_once() {
    let mac = on_battery(&[JOB], Some(45));
    mac.turn_on(Status::Training);
    mac.power.set(PowerState::Battery, 31);
    thread::sleep(Duration::from_millis(100));
    assert_eq!(mac.client.reasons(), []); // below 40 only stops new jobs
    for percent in [30, 30, 29] {
        mac.power.set(PowerState::Battery, percent);
    }
    wait_until("it's stopped", || !mac.client.reasons().is_empty());
    thread::sleep(Duration::from_millis(100));
    assert_eq!(mac.client.reasons(), [StopReason::LowBattery]);
}

#[test]
fn below_40_percent_on_battery_is_low_until_plugged_in() {
    let mac = on_battery(&[], Some(45));
    mac.turn_on(Status::Available);
    for (state, percent, status) in [
        (PowerState::Battery, 39, Status::LowBattery),
        (PowerState::Ac, 39, Status::Available), // charging: takes jobs right away
        (PowerState::Battery, 40, Status::Available),
    ] {
        mac.power.set(state, percent);
        assert_eq!(mac.now().status, status);
    }
}

#[test]
fn power_only_still_says_on_battery_when_low() {
    let mac = Mac::with(&[JOB], FakePower::new(PowerState::Ac, Some(20)));
    mac.turn_on(Status::Training);
    mac.power.set(PowerState::Battery, 20);
    wait_until("it's stopped", || !mac.client.reasons().is_empty());
    assert_eq!(mac.client.reasons(), [StopReason::OnBattery]);
}

#[test]
fn a_mac_without_a_battery_is_never_low() {
    let mac = on_battery(&[], None);
    mac.turn_on(Status::Available);
    assert_eq!(mac.now().battery_percent, None);
}

// The lid

#[test]
fn the_lid_notice_shows_once_on_a_macbook() {
    let mac = Mac::new(&[]);
    assert!(!mac.now().lid_notice);
    mac.sharing.set_on(true);
    assert!(mac.now().lid_notice);
    mac.sharing.dismiss_lid_notice();
    assert!(!mac.now().lid_notice);
    mac.turn_off();
    mac.sharing.set_on(true);
    assert!(!mac.now().lid_notice && mac.settings.get().lid_notice_shown);
}

#[test]
fn no_lid_notice_without_a_battery() {
    let mac = Mac::with(&[], FakePower::new(PowerState::Ac, None));
    mac.turn_on(Status::Available);
    assert!(!mac.now().lid_notice);
}

// Changed limits

#[test]
fn changed_settings_restart_an_idle_engine() {
    let mac = Mac::new(&[]);
    mac.turn_on(Status::Available);
    mac.settings.update(|s| {
        s.only_on_power = false;
        s.memory_cap_percent = 50;
    });
    mac.sharing.apply_settings();
    wait_until("it restarted with them", || {
        let args = recorded(&mac.dir, ".engine");
        !args.contains("--only-on-power") && args.contains("--max-model-gb 8.0")
    });
    mac.wait_for(Status::Available);
    assert_eq!(mac.runner.pids().len(), 1);
}

#[test]
fn changed_settings_wait_for_the_job_to_end() {
    let mac = Mac::new(&[JOB, JOB_END]);
    mac.turn_on(Status::Training);
    mac.settings.update(|s| s.memory_cap_percent = 50);
    mac.sharing.apply_settings();
    assert!(mac.now().settings_pending);
    let restarted = || recorded(&mac.dir, ".engine").contains("--max-model-gb 8.0");
    assert!(!restarted()); // the friend's job isn't cut short
    wait_until("it restarted after the job", restarted);
    assert_eq!(mac.client.reasons(), []);
    assert!(!mac.now().settings_pending);
}

#[test]
fn unchanged_settings_dont_restart() {
    let mac = Mac::new(&[JOB]);
    mac.turn_on(Status::Training);
    let pids = mac.runner.pids();
    mac.sharing.apply_settings();
    mac.settings.update(|s| s.memory_cap_percent = 50);
    mac.settings.update(|s| s.memory_cap_percent = 75); // changed and changed back
    mac.sharing.apply_settings();
    assert!(!mac.now().settings_pending);
    thread::sleep(Duration::from_millis(100));
    assert!(mac.runner.pids() == pids && mac.now().status == Status::Training);
}

#[test]
fn changed_settings_while_off_just_wait() {
    let mac = Mac::new(&[]);
    mac.settings.update(|s| s.memory_cap_percent = 50);
    mac.sharing.apply_settings();
    thread::sleep(Duration::from_millis(50));
    let now = mac.now();
    assert!(now.status == Status::Off && !now.settings_pending && mac.runner.pids().is_empty());
}

// Words

#[test]
fn every_state_reads_in_words() {
    use Status::*;
    let all = [Off, Starting, Available, Training, Trained, Paused, LowBattery, Error("Port in use".into())];
    let titles: std::collections::HashSet<_> = all.iter().map(Status::title).collect();
    assert_eq!(titles.len(), all.len());
    assert!(all.iter().all(|s| !s.title().is_empty() && !s.detail().is_empty()));
    assert_eq!(all[7].detail(), "Port in use");
    let (on, paused, busy, done) = (Some("On"), Some("Paused"), Some("Training"), Some("Done"));
    assert_eq!(all.each_ref().map(Status::badge), [None, on, on, busy, done, paused, paused, Some("Error")]);
    // The menu bar icon is bright only while this Mac takes jobs. A finished job needs no sign.
    let (online, away) = (Icon::Online, Icon::Away);
    assert_eq!(all.each_ref().map(Status::icon), [away, away, online, Icon::Training, online, away, away, Icon::Error]);
    assert_eq!([WhileAway, NoInternet, Helping].each_ref().map(Status::icon), [away, away, Icon::Training]);
}

// Its owner

#[test]
fn others_have_it_only_while_its_owner_is_away() {
    let mac = Mac::new(&[]);
    mac.spare.quiet_for(Duration::from_secs(60));
    mac.spare.free(5.2);
    mac.turn_on(Status::WhileAway);
    assert_eq!(mac.now().offer, Offer { available: false, room_gb: 5.0 });
    // The owner's own runs can.
    wait_until("it's free for them", || mac.sharing.for_own_runs().is_some_and(|(_, free)| free));
    mac.spare.quiet_for(Duration::from_secs(301));
    mac.wait_for(Status::Available);
    mac.spare.free(3.9);
    mac.wait("less is free", |now| now.offer == Offer { available: true, room_gb: 3.5 });
    let told = mac.client.offers.lock().unwrap().clone();
    assert_eq!(told, [(false, 5.0), (true, 5.0), (true, 3.5)].map(|(available, room_gb)| Offer { available, room_gb }));
}

#[test]
fn an_engine_that_keeps_somebodys_run_is_ended_when_the_owner_is_back() {
    let mac = Mac::new(&[JOB]);
    std::fs::write(mac.dir.join("args.owner"), "a-friend").unwrap();
    mac.turn_on(Status::Training);
    let first = mac.runner.pids();
    mac.spare.quiet_for(Duration::ZERO);
    let start = Instant::now();
    wait_until("it's told", || mac.client.offers.lock().unwrap().last().is_some_and(|offer| !offer.available));
    std::thread::sleep(Duration::from_secs(6));
    assert_eq!(mac.runner.pids(), first); // there's time for the group that it's computing
    wait_until("it's ended", || mac.runner.pids().iter().all(|pid| !first.contains(pid)));
    assert!((6..10).contains(&start.elapsed().as_secs()), "{:?}", start.elapsed());
    assert!(mac.client.reasons().is_empty()); // the engine ends their run itself, once it's told
}

#[test]
fn the_owners_own_run_stays() {
    let mac = Mac::new(&[JOB]);
    mac.turn_on(Status::Training);
    let first = mac.runner.pids();
    mac.spare.quiet_for(Duration::ZERO);
    std::thread::sleep(Duration::from_secs(8));
    assert_eq!(mac.runner.pids(), first);
}
