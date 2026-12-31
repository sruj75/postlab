//! PostLab put together, driven as the page and the menu bar drive it.

mod common;
mod people;

use std::collections::HashMap;
use std::mem::{Discriminant, discriminant};
use std::path::PathBuf;
use std::sync::{Arc, Mutex};
use std::time::{Duration, Instant};

use common::*;
use people::wire::Wire;
use people::{Person, World};
use postlab_core::app::{App, Ask, Config, DraftChange, LogName, SetupConfig};
use postlab_core::hosts::HostInfo;
use postlab_core::identity::Key;
use postlab_core::jobs::TrainSettings;
use postlab_core::login::LoginItem;
use postlab_core::paths::AppPaths;
use postlab_core::power::PowerState;
use postlab_core::process::{Command, ProcessRunner};
use postlab_core::secrets::{Keychain, MemorySecrets, Secrets};
use postlab_core::settings::{Page, Settings, SettingsData};
use postlab_core::setup::{Layout, Stamp, Step};
use postlab_core::sharing::Icon;
use postlab_core::update::{InTheWay, Update};
use postlab_core::view::*;
use postlab_core::window::Screen;
use postlab_core::words::MODELS;

const LINK_PAGE: &str = "https://example.test/connect/";

/// The app, and the page as the parts it was sent left it.
struct Window {
    app: App,
    seen: Arc<Mutex<HashMap<Discriminant<Part>, Part>>>,
    /// Every part it was ever sent, as JSON.
    all: Arc<Mutex<String>>,
    runner: ProcessRunner,
    friends: Mutex<HashMap<char, Person>>,
    keys: Arc<MemorySecrets>,
    settings: Settings,
    client: Arc<FakeEngine>,
    power: Arc<FakePower>,
    dir: TempDir,
}

/// One part of the page as it is now.
macro_rules! shown {
    ($page:expr, $part:ident) => {
        $page
            .seen
            .lock()
            .unwrap()
            .values()
            .find_map(|part| if let Part::$part(view) = part { Some(view.clone()) } else { None })
            .expect("the page was sent everything")
    };
}

/// Not sharing yet.
fn quiet() -> SettingsData {
    SettingsData { sharing: false, ..SettingsData::default() }
}

impl Window {
    fn new(env: &[(&str, &str)]) -> Self {
        Self::with(env, SetupConfig::NotNeeded)
    }

    fn with(env: &[(&str, &str)], setup: SetupConfig) -> Self {
        Self::with_settings(env, setup, quiet())
    }

    fn with_settings(env: &[(&str, &str)], setup: SetupConfig, settings: SettingsData) -> Self {
        Self::open(env, setup, Settings::in_memory(settings))
    }

    fn held(settings: Settings) -> Self {
        Self::build(&[], SetupConfig::NotNeeded, settings, true, Some("You"))
    }

    fn open(env: &[(&str, &str)], setup: SetupConfig, settings: Settings) -> Self {
        Self::build(env, setup, settings, false, Some("You"))
    }

    fn build(env: &[(&str, &str)], setup: SetupConfig, settings: Settings, held: bool, name: Option<&str>) -> Self {
        let dir = TempDir::new();
        let helpers = fake_helpers(&dir, env);
        let (runner, keys, client) = (helpers.runner.clone(), Arc::default(), Arc::<FakeEngine>::default());
        std::fs::write(dir.join("args.state"), serde_json::to_string(&host_info("info_idle.json")).unwrap()).unwrap();
        let sample = dir.join("pirate_toy.jsonl");
        std::fs::write(&sample, "{}").unwrap();
        let power = FakePower::new(PowerState::Ac, Some(80));
        let config = Config {
            helpers,
            paths: AppPaths::new(&dir.join("home")),
            settings: settings.clone(),
            keys: Arc::<MemorySecrets>::clone(&keys),
            setup,
            sample,
            package: "/Applications/PostLab.app/postlab.whl".into(),
            version: "0.5.0".into(),
            link_page: LINK_PAGE.into(),
            account: Some("Srujan Rao".into()),
            engine: client.clone(),
            power: power.clone(),
            sleep: Arc::<FakeSleep>::default(),
            spare: Arc::<FakeSpare>::default(),
            chip: "Apple M2".into(),
            macos: "26.5.2".into(),
            memory_gb: 8.0,
            held,
            login: LoginItem::new(&dir.0, "test.postlab", &dir.join("Applications/PostLab.app/Contents/MacOS/PostLab")),
        };
        let seen = Arc::<Mutex<HashMap<_, _>>>::default();
        let all = Arc::<Mutex<String>>::default();
        let (page, log) = (seen.clone(), all.clone());
        let app = App::new(config, move |part| {
            log.lock().unwrap().push_str(&serde_json::to_string(&part).unwrap());
            page.lock().unwrap().insert(discriminant(&part), part);
        });
        wait_until("the page was sent everything", || seen.lock().unwrap().len() == 10);
        if let Some(name) = name {
            app.set_name(name).unwrap();
        }
        Self { app, seen, all, runner, friends: Mutex::default(), keys, settings, client, power, dir }
    }

    fn begin(&self, page: Page, share: bool) {
        self.app.show_page(page);
        self.app.set_sharing(share, true);
    }

    /// Connected with Asha, Ben or Chen, who has one Mac.
    fn meets(&self, letter: char) {
        let friend = World::now().person(match letter {
            'a' => "Asha",
            'b' => "Ben",
            _ => "Chen",
        });
        connect(self.app.connections(), &friend.list);
        self.friends.lock().unwrap().insert(letter, friend);
    }

    /// The ID of that friend's Mac.
    fn mac(&self, letter: char) -> String {
        self.friends
            .lock()
            .unwrap()
            .get(&letter)
            .map_or_else(|| id(letter), |f| f.key("host-identity").id().to_string())
    }

    /// Started, and connected with these people, whose Macs are free.
    fn with_friends(env: &[(&str, &str)], letters: &[char]) -> Self {
        let page = Self::new(env);
        page.begin(Page::NewJob, false);
        page.app.show_page(Page::NewJob);
        for (at, letter) in letters.iter().enumerate() {
            page.meets(*letter); // one after another, so their ports are in this order too
            wait_until("their Mac is free", || {
                let hosts = shown!(page, Hosts);
                hosts.len() == at + 1 && hosts.iter().all(|host| host.can_take_jobs)
            });
        }
        page
    }

    fn with_friend(env: &[(&str, &str)]) -> Self {
        Self::with_friends(env, &['a'])
    }

    /// And its job is done.
    fn done(env: &[(&str, &str)]) -> (Self, String) {
        let page = Self::with_friend(&[env, &[("FAKE_SESSION", "1")]].concat());
        page.app.show_page(Page::NewJob);
        page.app.use_sample();
        wait_until("Train is on", || shown!(page, Draft).missing.is_none());
        page.app.train();
        wait_until("the job is done", || page.job().is_some_and(|job| job.done));
        let id = page.job().unwrap().id;
        (page, id)
    }

    fn job(&self) -> Option<JobView> {
        shown!(self, Job).map(|job| *job)
    }
}

impl Drop for Window {
    fn drop(&mut self) {
        self.app.shut_down();
    }
}

// First launch

/// PostLab on an empty Mac, or after an update, that can't be installed before `online` is there.
fn installing(dir: &TempDir, settings: SettingsData) -> Window {
    let script = format!("echo asking; test -e '{}' || {{ echo no network; exit 2; }}", dir.join("online").display());
    let command = Command { merge_stderr: true, ..sh(&script) };
    let setup = SetupConfig::Needed {
        layout: Layout { root: dir.join("runtime") },
        expected: Stamp { app_version: "0.4.0".into(), wheel_sha256: "abc".into() },
        steps: vec![Step { title: "Install Python 3.11".into(), command, prepare: None }],
    };
    Window::with_settings(&[], setup, settings)
}

#[test]
fn a_new_mac_gets_to_start_by_itself_and_shares() {
    let dir = TempDir::new();
    let page = installing(&dir, SettingsData::default());
    wait_until("it tried to", || shown!(page, App).setup.is_some_and(|s| s.problem.is_some()));
    assert_eq!(shown!(page, App).screen, Screen::Welcome);
    assert!(!shown!(page, Share).on);
    assert_eq!(page.app.first_page().as_deref(), Some("https://example.test/connect/#first-start"));
    assert_eq!(page.app.first_page(), None); // once, ever
    std::fs::write(dir.join("online"), "").unwrap();
    page.app.start_setup();
    wait_until("it's home, and shares", || shown!(page, App).screen == Screen::Home && shown!(page, Share).on);
    assert_eq!(shown!(page, App).page, Page::Start);
    assert!(page.settings.get().started);
}

#[test]
fn an_invitation_is_answered_while_postlab_installs_itself() {
    let dir = TempDir::new();
    let (page, asha) = (installing(&dir, SettingsData::default()), World::now().person("Asha"));
    page.app.open_link(&asha.link());
    assert_eq!(page.app.first_page(), None); // there's nothing left to look for
    wait_until("it asks", || shown!(page, Network).asking.is_some_and(|asking| asking.name == "Asha"));
    act(&page, says("connect")).unwrap();
    wait_until("they're there", || shown!(page, Network).waiting.len() == 1);
    assert_eq!(shown!(page, App).screen, Screen::Welcome);
    std::fs::write(dir.join("online"), "").unwrap();
    page.app.start_setup();
    wait_until("it's home, with them", || shown!(page, App).screen == Screen::Home);
    assert_eq!(shown!(page, App).page, Page::Network);
    wait_until("and tells them", || recorded(&page.dir, ".link").contains(r#""cmd":"ask""#));
}

#[test]
fn setup_shows_its_failure_and_can_be_tried_again() {
    let dir = TempDir::new();
    let page = installing(&dir, SettingsData { started: true, ..quiet() }); // after an update
    page.app.set_sharing(true, false); // nothing to share with yet
    page.meets('a');
    wait_until("setup failed", || shown!(page, App).setup.is_some_and(|s| s.problem.is_some()));
    let view = shown!(page, App);
    let setup = view.setup.unwrap();
    assert_eq!((view.screen, setup.step), (Screen::Setup, 0));
    assert_eq!(setup.problem.as_deref(), Some("sh exited with code 2"));
    assert_eq!(setup.lines, ["asking", "no network"]);
    assert!(page.runner.pids().is_empty()); // no engine, no link: there's no Python to run them
    std::fs::write(dir.join("online"), "").unwrap();
    page.app.start_setup();
    // The interpreter isn't really there, but the steps all ran.
    wait_until("it's home, and linked", || {
        shown!(page, App).screen == Screen::Home && shown!(page, Hosts)[0].can_take_jobs
    });
}

#[test]
fn an_incomplete_copy_says_so() {
    let page = Window::with(&[], SetupConfig::Impossible("it's missing its Python files".into()));
    page.begin(Page::Network, false);
    assert_ne!(shown!(page, App).screen, Screen::Home);
    assert_eq!(shown!(page, App).broken.as_deref(), Some("it's missing its Python files"));
}

#[test]
fn the_real_parts_come_from_the_app_and_its_home() {
    let dir = TempDir::new();
    let bundle_id = format!("com.srujan.postlab.test-{}", postlab_core::keyfile::uuid());
    let uv = dir.join("Helpers/uv");
    let real = |env: &[(&str, String)]| {
        let env = env.iter().map(|(k, v)| (k.to_string(), v.clone())).collect();
        Config::real(&dir.0, env, &dir.join("Resources"), uv.clone(), &bundle_id, "0.4.0")
    };
    let config = real(&[]);
    assert!(matches!(config.setup, SetupConfig::Impossible(_))); // nothing's in this "app"
    // The Keychain service is the bundle ID, so a check build never sees the installed one's keys.
    config.keys.set("host-key", "k").unwrap();
    let same = Keychain::new(&bundle_id);
    assert_eq!(same.get("host-key").unwrap().as_deref(), Some("k"));
    same.delete("host-key").unwrap();
    // Python's home is the app's too, whatever the environment says.
    let dev = real(&[("POSTLAB_DEV_PYTHON_PROJECT", "/repo/python".into()), ("HOME", "/Users/me".into())]);
    assert!(matches!(dev.setup, SetupConfig::NotNeeded));
    assert_eq!(dev.sample, PathBuf::from("/repo/python/src/postlab/recipes/data/pirate_toy.jsonl"));
    let command = (dev.helpers.command)("postlab.engine", vec![]);
    assert_eq!(command.env["HOME"], dir.0.display().to_string());
    assert!(command.stderr_log.unwrap().starts_with(dir.join("Library/Logs/PostLab")));
}

// Updates

fn ready() -> Update {
    Update::Ready { version: "0.5.1".into(), problem: None }
}

/// Until it's settled whether there's a new version, nothing starts that it would have to stop.
#[test]
fn nothing_starts_before_the_first_look_for_an_update() {
    let settings = Settings::in_memory(SettingsData { started: true, sharing: true, ..SettingsData::default() });
    let page = Window::held(settings);
    std::thread::sleep(Duration::from_millis(100));
    assert!(!shown!(page, Share).on);
    page.app.show_update(Update::Installing);
    wait_until("it says so", || shown!(page, App).updating);
    page.app.show_update(Update::None);
    page.app.release();
    wait_until("it shares", || shown!(page, Share).endpoint_id.is_some());
}

#[test]
fn an_update_waits_for_the_window_and_for_jobs() {
    let page = Window::with_friend(&[("FAKE_HANG", "1")]);
    page.app.show_update(ready());
    wait_until("it shows", || shown!(page, App).update.is_some_and(|u| u.can && u.text.contains("close this window")));
    page.app.set_visible(false);
    assert_eq!(page.app.in_the_way(), None);
    page.app.use_sample();
    wait_until("Train is on", || shown!(page, Draft).missing.is_none());
    page.app.train();
    assert_eq!(page.app.in_the_way(), Some(InTheWay::OwnJob));
    assert!(!page.app.stop_for_update());
    wait_until("it can't be pressed", || shown!(page, App).update.is_some_and(|u| !u.can));
}

#[test]
fn an_update_never_stops_a_friends_job_not_even_one_thats_loading() {
    for env in [("FAKE_ENGINE_JOB", "1"), ("FAKE_ENGINE_LOADING", "1")] {
        let page = Window::new(&[env]);
        page.begin(Page::Share, true);
        page.app.set_visible(false);
        wait_until("a job is there", || page.app.in_the_way() == Some(InTheWay::FriendsJob));
        assert!(!page.app.stop_for_update() && page.app.is_sharing());
        assert!(page.app.quit_warning().is_some());
    }
}

#[test]
fn sharing_stops_for_an_update_and_returns_if_it_fails() {
    let page = Window::new(&[]);
    page.begin(Page::Share, true);
    wait_until("it shares", || shown!(page, Share).endpoint_id.is_some());
    assert!(page.app.stop_for_update() && !page.app.is_sharing());
    assert!(page.settings.get().sharing, "it's still what the user chose");
    page.app.release();
    wait_until("it shares again", || shown!(page, Share).endpoint_id.is_some());
}

// Fine-tuning

#[test]
fn from_a_friends_mac_to_a_done_job() {
    let page = Window::with_friend(&[("FAKE_SESSION", "1")]);
    let host = shown!(page, Hosts)[0].clone();
    assert_eq!((host.name.as_str(), host.status, host.tone), ("Asha's Apple M2, 8 GB", "Idle", Tone::Good));
    assert_eq!(host.path, Some(PathView { relay: true, rtt_ms: Some(40.0) }));
    // SPEC-design: 4 clicks or fewer. New fine-tune, Use sample, Train.
    page.app.show_page(Page::NewJob);
    wait_until("it asks for a dataset", || shown!(page, Draft).missing == Some("Choose a dataset."));
    page.app.use_sample();
    wait_until("Train is on", || shown!(page, Draft).missing.is_none());
    let draft = shown!(page, Draft);
    assert_eq!(draft.host_id.as_ref(), Some(&host.id)); // picked by itself
    let dataset = draft.dataset.unwrap();
    assert!(dataset.ok && dataset.name == "Pirate sample");
    assert_eq!(dataset.result.as_deref(), Some("120 examples · 31k tokens · 2 truncated"));
    page.app.train();
    wait_until("the job is open and done", || page.job().is_some_and(|job| job.done));
    assert_eq!(shown!(page, App).page, Page::Jobs);
    let job = page.job().unwrap();
    assert_eq!((job.model.as_str(), job.dataset.as_str()), ("Qwen 2.5 · 0.5B", "Pirate sample"));
    assert_eq!((job.status, job.progress.as_str()), ("Done", "Step 3 of 3"));
    assert_eq!(job.points, [(1, 3.0), (2, 2.0), (3, 1.0)]);
    assert_eq!((job.first_loss, job.loss, job.trend), (Some(3.0), Some(1.0), "Too early to tell"));
    assert_eq!(job.settings.rank, Some(32));
    assert_eq!(job.answers.len(), 5);
    assert!(job.has_adapter);
    let result = job.result.unwrap();
    assert!(result.reachable && result.text.starts_with("Asha's Apple M2, 8 GB keeps this job's data"));
    wait_until("the list has it", || shown!(page, Jobs).first().is_some_and(|row| row.unfinished));
    // Jobs goes to the list when nothing runs.
    page.app.show_page(Page::Jobs);
    wait_until("the list shows", || page.job().is_none());
}

/// The others see at once that it's back, and can leave it messages.
#[test]
fn it_listens_with_nobody_connected_and_nothing_shared() {
    let page = Window::new(&[]);
    page.begin(Page::Share, false);
    let told = |n: usize| recorded(&page.dir, ".link").lines().nth(n).map(String::from);
    wait_until("it listens", || told(0).as_deref() == Some(r#"{"cmd":"peers","macs":{}}"#));
    let uses = |page: &Window| page.friends.lock().unwrap()[&'a'].key("link-identity").id();
    page.meets('a');
    wait_until("its helper knows Asha's Mac", || told(1).is_some_and(|line| line.contains(&uses(&page).to_string())));
    let running = page.runner.pids();
    page.app.shut_down();
    assert!(!running.is_empty() && !running.iter().any(|pid| is_alive(*pid)));
    assert_eq!(recorded(&page.dir, ".link-starts").lines().count(), 1);
}

impl Window {
    /// What this friend's Mac was last told about this one.
    fn told(&self, letter: char) -> Option<HostInfo> {
        self.told_to(&self.friends.lock().unwrap()[&letter])
    }

    fn told_to(&self, friend: &Person) -> Option<HostInfo> {
        let mac = friend.key("link-identity").id().to_string();
        let lines = recorded(&self.dir, ".link");
        let mut lines = lines.lines().filter_map(|line| serde_json::from_str::<serde_json::Value>(line).ok());
        let last = lines.rfind(|line| line["cmd"] == "say" && line["id"] == mac)?;
        serde_json::from_value(last["state"].clone()).unwrap()
    }
}

#[test]
fn everybody_connected_hears_at_once_how_this_mac_is_doing() {
    let page = Window::with_friends(&[], &['a', 'b']);
    assert!(page.told('a').is_none() && page.told('b').is_none()); // it isn't shared
    page.app.set_sharing(true, false);
    wait_until("it's idle", || page.told('a').is_some_and(|mac| !mac.busy) && page.told('a') == page.told('b'));
    let mac = page.told('a').unwrap();
    assert_eq!((mac.chip.as_str(), mac.memory_gb, mac.macos.as_str()), ("Apple M2", 8.0, "26.5.2"));
    assert_eq!((mac.version.as_str(), mac.max_model_gb), ("0.5.0", 6.0));
    page.power.set(PowerState::Battery, 80);
    wait_until("it's on battery", || page.told('a').is_some_and(|mac| mac.on_battery && mac.only_on_power));
    page.app.set_sharing(false, false);
    wait_until("it says nothing", || page.told('a').is_none() && page.told('b').is_none());
}

#[test]
fn only_whose_run_it_is_hears_that() {
    let page = Window::with_friends(&[("FAKE_ENGINE_JOB", "1")], &['a', 'b']);
    let asha = page.friends.lock().unwrap()[&'a'].id().to_string();
    std::fs::write(page.dir.join("args.owner"), &asha).unwrap();
    page.app.set_sharing(true, false);
    wait_until("both hear that it's busy", || ['a', 'b'].iter().all(|l| page.told(*l).is_some_and(|mac| mac.busy)));
    assert!(page.told('a').unwrap().yours && !page.told('b').unwrap().yours);
    assert!(!recorded(&page.dir, ".link").contains(&asha));
}

impl Window {
    fn friend_says(&self, letter: char, line: serde_json::Value) {
        self.say_of(&self.friends.lock().unwrap()[&letter], line);
    }

    fn say_of(&self, friend: &Person, mut line: serde_json::Value) {
        line["id"] = friend.key("link-identity").id().to_string().into();
        say(&self.dir, "link", &line.to_string());
    }

    /// This friend's Mac says how it's doing: free, but for `change`.
    fn says(&self, letter: char, change: impl FnOnce(&mut HostInfo)) {
        let mut info = host_info("info_idle.json");
        change(&mut info);
        self.friend_says(letter, serde_json::json!({"event": "state", "state": info}));
    }

    fn has_more_room(&self, letter: char) {
        self.says(letter, |mac| mac.max_model_gb = 12.0); // its name stays, which says 8 GB
        wait_until("it's known", || {
            shown!(self, Hosts).iter().any(|h| h.specs.as_ref().is_some_and(|specs| specs.max_model_gb == 12.0))
        });
    }

    fn is_gone(&self, letter: char) {
        self.friend_says(letter, serde_json::json!({"event": "peer", "there": false}));
    }
}

/// Two Macs, 2026-12-24: the renter said a host was free for up to 15 more seconds.
#[test]
fn whatever_happens_on_a_friends_mac_shows_at_once() {
    let page = Window::with_friends(&[], &['a', 'b']);
    page.app.set_visible(false); // the menu bar and scripts go by it too
    let shows = |status: &str, idle: u32| {
        let start = Instant::now();
        wait_until(status, || shown!(page, Hosts)[0].status == status);
        wait_until("they're counted", || shown!(page, Network).idle == idle);
        assert!(start.elapsed() < Duration::from_millis(500), "{:?}", start.elapsed());
        shown!(page, Hosts)[0].clone()
    };
    page.says('a', |mac| mac.busy = true);
    assert!(!shows("Training", 1).yours);
    page.is_gone('a');
    let gone = shows("Offline", 1);
    assert!(gone.path.is_none() && gone.specs.is_none() && gone.advice.is_none() && gone.seen.is_some());
    page.says('a', |_| {});
    shows("Idle", 2);
    assert_eq!(shown!(page, Hosts)[1].status, "Idle");
}

/// The recipe itself only hears of a dead connection half a minute later.
#[test]
fn a_running_job_says_when_its_host_is_out_of_reach() {
    let page = Window::with_friend(&[("FAKE_HANG", "1")]);
    page.app.use_sample();
    wait_until("Train is on", || shown!(page, Draft).missing.is_none());
    page.app.train();
    let shows = |status: &str| {
        wait_until(status, || page.job().is_some_and(|job| job.status == status && job.step == 2));
        page.job().unwrap()
    };
    assert!(shows("Training").notes.is_empty());
    page.is_gone('a');
    let job = shows("Waiting");
    assert_eq!((job.progress.as_str(), job.tone, job.running), ("Waiting at step 2 of 3", Tone::Warn, true));
    assert_eq!((job.seconds_left, job.tokens_per_second), (None, None));
    assert!(job.notes[0].starts_with("Can't reach Asha's Apple M2, 8 GB right now. This carries on by itself"));
    page.says('a', |mac| (mac.busy, mac.yours) = (true, true));
    assert!(shows("Training").notes.is_empty());
}

#[test]
fn a_draft_keeps_sensible_values_and_says_when_theyre_custom() {
    let page = Window::with_friend(&[("FAKE_VALIDATE_FAIL", "1")]);
    let change = |settings| page.app.change_draft(DraftChange { settings: Some(settings), ..Default::default() });
    let usual = TrainSettings::default();
    change(TrainSettings { steps: 300, ..usual });
    wait_until("300 steps", || shown!(page, Draft).settings.steps == 300);
    assert!(!shown!(page, Draft).custom); // Basic has that one
    change(TrainSettings { steps: 0, batch_size: 1000, learning_rate: f64::NAN, rank: 8 });
    wait_until("it's custom", || shown!(page, Draft).custom);
    assert_eq!(shown!(page, Draft).settings, TrainSettings { steps: 1, batch_size: 64, rank: 8, ..usual });
    page.app.use_dataset("/data/mine.jsonl".into());
    wait_until("the problem shows", || shown!(page, Draft).missing == Some("The dataset has a problem."));
    let dataset = shown!(page, Draft).dataset.unwrap();
    assert_eq!((dataset.name.as_str(), dataset.ok), ("mine.jsonl", false));
    assert_eq!(dataset.result.as_deref(), Some("line 3: not valid JSON"));
    // A model too big for the host is offered, but marked.
    page.says('a', |mac| mac.max_model_gb = 1.5);
    wait_until("only the small ones fit", || shown!(page, Draft).models.iter().filter(|m| m.fits).count() == 2);
}

#[test]
fn trying_a_job_and_finishing_it() {
    let (page, id) = Window::done(&[]);
    page.app.open_chat(&id).unwrap();
    page.app.ask_both("  ");
    page.app.ask_both("Where be the treasure?");
    wait_until("both answered", || {
        shown!(page, Chat)
            .is_some_and(|chat| chat.exchanges.len() == 1 && chat.exchanges[0].base.is_some() && chat.running)
    });
    page.says('a', |mac| (mac.busy, mac.yours) = (true, true));
    page.app.show_page(Page::Network); // leaving the job closes the chat
    wait_until("Hosts says which job holds it", || shown!(page, Hosts)[0].held_by.as_ref() == Some(&id));
    assert_eq!(shown!(page, Hosts)[0].status, "Waiting for you to finish");
    wait_until("the chat is gone", || shown!(page, Chat).is_none()); // sent after Hosts
    page.app.open_job(Some(id.clone()));
    page.app.finish_job(&id);
    wait_until("it's finished", || page.job().and_then(|job| job.result).is_some_and(|r| r.finished && !r.finishing));
    assert!(page.job().unwrap().result.unwrap().text.starts_with("Asha's Apple M2, 8 GB is free"));
    assert!(!shown!(page, Jobs)[0].unfinished);
    let copy = page.dir.join("copy");
    page.app.save_adapter(&id, &copy).unwrap();
    assert!(copy.join("adapter_model.safetensors").is_file());
    assert!(page.app.job_folder(&id).unwrap().ends_with("adapter"));
    assert!(page.app.job_folder("../..").is_none());
}

#[test]
fn finishing_needs_the_host() {
    let (page, id) = Window::done(&[]);
    page.app.disconnect(&page.friends.lock().unwrap()[&'a'].id().to_string()).unwrap();
    wait_until("it says why not", || {
        page.job().and_then(|job| job.result).is_some_and(|r| !r.reachable && r.text.contains("not connected"))
    });
    assert!(page.app.open_chat(&id).is_err());
    page.app.finish_job(&id);
    wait_until("it says why not", || {
        page.job().and_then(|job| job.result?.problem).is_some_and(|p| p.contains("can't be reached"))
    });
}

#[test]
fn a_cancelled_job_says_so_and_can_be_deleted() {
    let page = Window::with_friend(&[("FAKE_HANG", "1")]);
    page.app.use_sample();
    wait_until("Train is on", || shown!(page, Draft).missing.is_none());
    page.app.train();
    wait_until("it trains", || page.job().is_some_and(|job| job.step == 2));
    assert!(shown!(page, App).job_running && page.app.quit_warning().is_some());
    page.app.show_page(Page::NewJob);
    wait_until("one at a time", || shown!(page, Draft).missing == Some("Your other fine-tune is still running."));
    page.app.show_page(Page::Jobs); // opens the running one
    wait_until("it's open again", || page.job().is_some_and(|job| job.running));
    page.app.cancel_job(&page.job().unwrap().id);
    wait_until("it's cancelled", || page.job().is_some_and(|job| job.status == "Cancelled"));
    let id = page.job().unwrap().id;
    page.app.open_job(None);
    // It's "Cancelled" as soon as the recipe says so; the list waits for the process to be gone.
    wait_until("it can be deleted", || shown!(page, Jobs)[0].status == "Cancelled");
    page.app.delete_job(&id).unwrap();
    wait_until("it's gone", || shown!(page, Jobs).is_empty());
    assert_eq!(page.app.quit_warning(), None);
}

/// What the page sends is JSON, and only these actions exist.
#[test]
fn the_page_asks_in_json() {
    let page = Window::new(&[]);
    let act = |json: &str| serde_json::from_str(json).map(|action| page.app.act(action));
    act(r#"{"do":"changeDraft","change":{"baseModel":" me/tiny "}}"#).unwrap().unwrap();
    wait_until("the model changed", || shown!(page, Draft).base_model == "me/tiny");
    let nobody = act(r#"{"do":"disconnect","person":"x"}"#).unwrap();
    assert_eq!(nobody.unwrap_err(), "PostLab doesn't know that person.");
    for json in
        [r#"{"do":"openFile","path":"/etc/passwd"}"#, r#"{"do":"changeDraft","change":{"dataset":"/etc/passwd"}}"#]
    {
        assert!(act(json).is_err(), "{json}");
    }
}

// Sharing

/// SPEC-auto-update: on stays on after a restart, and off stays off.
#[test]
fn sharing_is_as_it_was_left() {
    let page = Window::new(&[]);
    page.begin(Page::NewJob, true);
    wait_until("it shares by itself", || shown!(page, Share).endpoint_id.is_some());
    let again = Window::open(&[], SetupConfig::NotNeeded, page.settings.clone());
    wait_until("it shares again", || shown!(again, Share).endpoint_id.is_some());
    assert!(again.app.set_sharing(false, false));
    let off = Window::open(&[], SetupConfig::NotNeeded, page.settings.clone());
    off.begin(Page::NewJob, false);
    wait_until("it's home", || shown!(off, App).screen == Screen::Home);
    std::thread::sleep(Duration::from_millis(100));
    assert!(!shown!(off, Share).on);
}

#[test]
fn opening_at_login_is_turned_on_once() {
    let page = Window::new(&[]);
    let agent = page.dir.join("Library/LaunchAgents/test.postlab.plist");
    wait_until("it's on", || shown!(page, Share).open_at_login == Some(true));
    let written = plist::Value::from_file(&agent).unwrap().into_dictionary().unwrap();
    let args = written["ProgramArguments"].as_array().unwrap();
    assert!(args[0].as_string().unwrap().ends_with("Applications/PostLab.app/Contents/MacOS/PostLab"));
    assert_eq!(args[1].as_string(), Some("--background"));
    assert_eq!(written["AbandonProcessGroup"].as_boolean(), Some(true));
    page.app.set_open_at_login(false).unwrap();
    assert!(!agent.exists());
    // The next launch leaves it off.
    let again = Window::open(&[], SetupConfig::NotNeeded, page.settings.clone());
    wait_until("it's home", || shown!(again, App).screen == Screen::Home);
    std::thread::sleep(Duration::from_millis(100));
    assert_eq!(shown!(again, Share).open_at_login, Some(false));
    // A copy opened from a disk image or Downloads can't be there at the next login.
    assert!(LoginItem::new(&page.dir.0, "x", "/Volumes/PostLab/PostLab.app/Contents/MacOS/PostLab".as_ref()).is_none());
}

/// It writes answers for a run on another Mac: nothing is lost when that ends.
#[test]
fn a_mac_that_helps_is_in_nobodys_way() {
    let page = Window::with_friend(&[("FAKE_ENGINE_HELPS", "1")]);
    page.app.set_sharing(true, false);
    wait_until("it helps", || shown!(page, Share).title == "Helping with a run");
    assert!(shown!(page, Share).job.is_none() && !shown!(page, Menu).friends_job);
    assert_eq!(shown!(page, Menu).state, "Helping with a run");
    wait_until("they hear that it's free", || page.told('a').is_some_and(|mac| mac.helping && !mac.busy));
    assert!(page.app.quit_warning().is_none() && page.app.in_the_way() != Some(InTheWay::FriendsJob));
    std::fs::write(page.dir.join("args.gave-way"), "").unwrap();
    wait_until("a job has it", || page.told('a').is_some_and(|mac| mac.busy && !mac.helping));
    assert!(!page.app.set_sharing(false, false), "it asks first");
}

#[test]
fn stopping_during_a_friends_job_asks_first() {
    let page = Window::new(&[("FAKE_ENGINE_JOB", "1")]);
    page.begin(Page::Network, false);
    wait_until("it's home", || shown!(page, App).screen == Screen::Home);
    page.app.set_sharing(true, false);
    wait_until("a job runs", || shown!(page, Share).job.is_some_and(|job| job.step == 2));
    let share = shown!(page, Share);
    assert_eq!((share.title, share.job.unwrap().model.as_str()), ("In use", "Qwen 2.5 · 0.5B"));
    assert_eq!((share.memory_cap_gb, share.battery_percent), (6.0, Some(80)));
    assert!(share.lid_notice);
    page.app.set_sharing(false, false); // from the menu bar, on any page
    wait_until("it asks", || shown!(page, App).ask == Some(Ask::StopSharing));
    assert!(shown!(page, App).page == Page::Share && shown!(page, Share).on);
    page.app.stop_friends_job();
    wait_until("the engine was told", || !page.client.reasons().is_empty());
    page.app.set_sharing(false, true);
    wait_until("it's off", || !shown!(page, Share).on && shown!(page, App).ask.is_none());
}

/// SPEC-desktop: a key is never sent to the page.
#[test]
fn the_menu_bar_says_whats_going_on() {
    let page = Window::with_friend(&[("FAKE_HANG", "1"), ("FAKE_ENGINE_JOB", "1")]);
    let menu = shown!(page, Menu);
    assert_eq!((menu.state.as_str(), menu.own_job, menu.icon), ("Not lending", None, Icon::Away));
    assert!(menu.can_share && !menu.sharing && !menu.friends_job);

    page.app.use_sample();
    wait_until("Train is on", || shown!(page, Draft).missing.is_none());
    page.app.train();
    wait_until("the menu shows the job", || {
        shown!(page, Menu).own_job.is_some_and(|job| job.starts_with("Your fine-tune: step "))
    });

    assert!(page.app.set_sharing(true, false));
    wait_until("the menu shows the friend's job", || shown!(page, Menu).friends_job);
    let menu = shown!(page, Menu);
    assert!(menu.state.starts_with("In use: step ") && menu.sharing);
    assert_eq!(menu.icon, Icon::Training);
    assert!(!page.app.set_sharing(false, false), "it asks first");
}

#[test]
fn no_key_ever_reaches_the_page() {
    let (page, id) = Window::done(&[]);
    page.app.open_chat(&id).unwrap();
    page.app.set_sharing(true, false);
    wait_until("it shares", || shown!(page, Share).endpoint_id.is_some());
    page.app.start_self_test(5);
    wait_until("the Self-test is over", || shown!(page, SelfTest).passed == Some(true));
    wait_until("scripts can connect", || shown!(page, App).scripts.ready);
    assert_eq!(shown!(page, App).scripts.install, "pip install '/Applications/PostLab.app/postlab.whl[training]'");
    page.app.new_script_key().unwrap();
    page.app.shut_down();
    let secret = |account: &str| page.keys.get(account).unwrap().unwrap();
    let scripts = std::fs::read(page.dir.join("home/Library/Application Support/PostLab/scripts.json")).unwrap();
    let scripts: serde_json::Value = serde_json::from_slice(&scripts).unwrap();
    let script_key = scripts["key"].as_str().unwrap().to_owned();
    let all = page.all.lock().unwrap();
    assert!(all.contains("Asha") && all.contains(&page.mac('a'))); // it did see the rest
    for secret in
        [&secret("host-key"), &secret("host-identity"), &secret("link-identity"), &secret("person"), &script_key]
    {
        assert!(!all.contains(secret.as_str()));
    }
}

#[test]
fn the_self_test_is_shown_with_its_checks() {
    let page = Window::new(&[]);
    page.begin(Page::SelfTest, false);
    page.app.start_self_test(5);
    wait_until("it passed", || shown!(page, SelfTest).last.is_some());
    let test = shown!(page, SelfTest);
    assert_eq!((test.status.as_str(), test.passed, test.running), ("Self-test passed", Some(true), false));
    assert!(test.checks.len() == 3 && test.last.unwrap().passed && test.report.is_some());
    assert!(test.answers.iter().all(|a| a.finetuned_pirate && !a.base_pirate));
}

/// Changes are sent together, and nothing is sent when nothing changed.
#[test]
fn only_what_changed_is_sent() {
    let page = Window::new(&[]);
    std::thread::sleep(Duration::from_millis(100));
    page.all.lock().unwrap().clear();
    page.app.set_advanced(true);
    page.app.set_advanced(true);
    wait_until("it was sent", || !page.all.lock().unwrap().is_empty());
    std::thread::sleep(Duration::from_millis(100));
    let sent = page.all.lock().unwrap().clone();
    assert_eq!(sent.matches(r#""part":"#).count(), 1, "{sent}");
    assert!(sent.contains(r#""part":"app""#));
}

// Which Mac gets it

impl Window {
    fn train_on_the_sample(&self) {
        self.app.use_sample();
        wait_until("Train is on", || shown!(self, Draft).missing.is_none());
        self.app.train();
    }

    fn end(&self) -> JobView {
        wait_until("the job is over", || self.job().is_some_and(|job| !job.running));
        self.job().unwrap()
    }
}

#[test]
fn a_job_runs_on_a_mac_nobody_picked() {
    let page = Window::with_friends(&[("FAKE_SESSION", "1")], &['a']);
    let host = shown!(page, Hosts)[0].id.clone();
    wait_until("it's picked", || shown!(page, Draft).host_id.as_ref() == Some(&host));
    let draft = shown!(page, Draft);
    assert!(draft.any && draft.why_not.is_empty());
    page.train_on_the_sample();
    assert!(page.end().done);
}

/// From the clean VM: a job that ended badly kept the only host "Busy" for 30 minutes.
#[test]
fn a_job_that_failed_frees_its_host_by_itself() {
    let page = Window::with_friend(&[("FAKE_SESSION", "1"), ("FAKE_RECIPE_FAIL", "1")]);
    page.app.show_page(Page::NewJob);
    page.app.use_sample();
    wait_until("Train is on", || shown!(page, Draft).missing.is_none());
    page.app.train();
    let job = page.end();
    assert!(!job.done);
    wait_until("it's closed on the host", || recorded(&page.dir, ".close").contains("--session s_abc123"));
}

#[test]
fn while_this_mac_sleeps_nobody_is_there_and_then_they_are_again() {
    let page = Window::with_friends(&[], &['a', 'b']);
    let online = || shown!(page, Hosts).iter().filter(|host| host.can_take_jobs).count();
    page.power.sleeps(true);
    assert!(recorded(&page.dir, ".link").trim_end().ends_with(r#"{"cmd":"sleep"}"#)); // they've heard by now
    wait_until("nobody is there", || online() == 0);
    page.power.sleeps(false);
    wait_until("both are back", || online() == 2);
}

#[test]
fn the_biggest_free_mac_gets_it_and_a_refusal_sends_it_to_the_next() {
    let page = Window::with_friends(&[("FAKE_REFUSE", "45002:busy")], &['a', 'b']);
    page.has_more_room('b');
    let biggest = |page: &Window| {
        let hosts = shown!(page, Hosts);
        hosts.iter().find(|h| h.specs.as_ref().is_some_and(|s| s.max_model_gb == 12.0)).map(|h| h.id.clone())
    };
    wait_until("the big one is next", || {
        let first = shown!(page, Draft).host_id;
        first.is_some() && first == biggest(&page)
    });
    page.train_on_the_sample();
    let job = page.end();
    assert!(job.done);
    assert_eq!(job.notes, ["Ben's Apple M2, 8 GB: busy with a job. Trying the next Mac."]);
    assert_eq!(job.host_name, "Asha's Apple M2, 8 GB");
    assert_eq!(shown!(page, Jobs).len(), 1);
}

#[test]
fn when_every_mac_refuses_it_says_why_for_each() {
    let page = Window::with_friends(&[("FAKE_REFUSE", "45001:busy")], &['a', 'b']);
    page.says('b', |info| info.on_battery = true);
    wait_until("it says so", || shown!(page, Draft).why_not == ["Ben's Apple M2, 8 GB: on battery"]);
    page.train_on_the_sample();
    let failure = page.end().failure.unwrap();
    assert_eq!(
        (failure.code.as_str(), failure.text.as_str()),
        (
            "no_mac",
            "No Mac could take this job. Asha's Apple M2, 8 GB: busy with a job. Ben's Apple M2, 8 GB: on battery."
        )
    );
}

#[test]
fn a_mac_picked_by_hand_is_the_only_one_tried() {
    let page = Window::with_friends(&[("FAKE_REFUSE", "45001:busy")], &['a', 'b']);
    let ids: Vec<_> = shown!(page, Hosts).iter().map(|host| host.id.clone()).collect();
    let pick = |id: &str| page.app.change_draft(DraftChange { host_id: Some(id.into()), ..Default::default() });
    pick(&ids[0]);
    wait_until("it's picked", || !shown!(page, Draft).any && shown!(page, Draft).custom);
    page.train_on_the_sample();
    assert_eq!(page.end().failure.unwrap().code, "busy");
    page.says('a', |info| info.busy = true);
    wait_until("it can't", || shown!(page, Draft).missing == Some("The Mac you picked can't take a job right now."));
    pick("");
    wait_until("any will do", || shown!(page, Draft).host_id.as_ref() == Some(&ids[1]));
}

// Scripts

impl Window {
    /// The gateway prints this.
    fn gateway_says(&self, line: &str) {
        say(&self.dir, "gateway", line);
    }

    fn gateway_heard(&self) -> Vec<serde_json::Value> {
        recorded(&self.dir, ".gateway").lines().filter_map(|line| serde_json::from_str(line).ok()).collect()
    }

    /// Asks for a Mac for the run `j_run`, as the gateway does, and returns the answer.
    fn script_asks(&self, ask: u32, only: Option<char>, refused: Option<&str>) -> serde_json::Value {
        wait_until("scripts can connect", || shown!(self, App).scripts.ready);
        self.gateway_says(
            &serde_json::json!({
                "event": "need_mac", "ask": ask, "id": "j_run", "name": "my first", "base_model": "Qwen/Qwen3-0.6B",
                "only": only.map(|letter| self.mac(letter)), "refused": refused,
            })
            .to_string(),
        );
        let answer = || self.gateway_heard().into_iter().find(|line| line["ask"] == ask);
        wait_until("it's answered", || answer().is_some());
        answer().unwrap()
    }

    /// The run `j_run` has the Mac with this letter, and this happened so far.
    fn run_goes(&self, letter: char, lines: &[&str]) {
        let folder = AppPaths::new(&self.dir.join("home")).rent_jobs().join("j_run");
        std::fs::create_dir_all(&folder).unwrap();
        // Now: a host forgets a run after a day, and then there's nothing to free or try.
        let now = time::OffsetDateTime::now_utc().replace_nanosecond(0).unwrap();
        let now = now.format(&time::format_description::well_known::Rfc3339).unwrap();
        let about = serde_json::json!({
            "job_id": "j_run", "source": "code", "created_at": now, "name": "my first",
            "base_model": "Qwen/Qwen3-0.6B", "rank": 32, "host_name": "Studio", "host_id": self.mac(letter),
        });
        std::fs::write(folder.join("job.json"), about.to_string()).unwrap();
        self.gateway_says(r#"{"event":"run","id":"j_run"}"#);
        for line in lines {
            use std::io::Write;
            let mut progress =
                std::fs::File::options().create(true).append(true).open(folder.join("progress.jsonl")).unwrap();
            writeln!(progress, "{line}").unwrap();
            self.gateway_says(&format!(r#"{{"event":"progress","id":"j_run","progress":{line}}}"#));
        }
    }
}

const STARTED: &str = r#"{"event":"started","job_id":"j_run","host":{"chip":"Apple M2","memory_gb":8.0}}"#;
const SESSION: &str = r#"{"event":"session","session_id":"s_1"}"#;
const STEP: &str = r#"{"event":"step","step":1,"loss":2.5,"tokens":100,"examples":4,"lr":0.0002,"elapsed_s":1.0}"#;

#[test]
fn a_script_gets_the_best_mac_and_the_next_when_that_one_refuses() {
    let page = Window::with_friends(&[], &['a', 'b']);
    page.has_more_room('b');
    let first = page.script_asks(1, None, None);
    assert_eq!((&first["cmd"], &first["name"]), (&"use".into(), &"Ben's Apple M2, 8 GB".into()));
    assert_eq!((&first["id"], &first["key"]), (&page.mac('b').into(), &"connected-so-no-key-needed".into()));
    assert_eq!(page.script_asks(2, None, Some("busy"))["name"], "Asha's Apple M2, 8 GB");
    let last = page.script_asks(3, None, Some("on_battery"));
    assert_eq!(last["cmd"], "none");
    assert_eq!(
        last["why"],
        "No Mac could take this job. Ben's Apple M2, 8 GB: busy with a job. Asha's Apple M2, 8 GB: on battery."
    );
}

/// Its Mac says so a moment after the run was closed.
#[test]
fn a_script_gets_the_mac_that_its_last_run_has_just_left() {
    let page = Window::with_friends(&[], &['a']);
    page.says('a', |mac| (mac.busy, mac.yours) = (true, true));
    wait_until("it's ours", || shown!(page, Hosts)[0].yours);
    std::thread::scope(|scope| {
        scope.spawn(|| {
            std::thread::sleep(Duration::from_millis(400));
            page.says('a', |_| {});
        });
        assert_eq!(page.script_asks(1, None, None)["name"], "Asha's Apple M2, 8 GB");
    });
    // Somebody else's run isn't waited for.
    page.says('a', |mac| mac.busy = true);
    wait_until("it's busy", || shown!(page, Hosts)[0].status == "Training");
    let start = Instant::now();
    assert_eq!(page.script_asks(2, None, None)["cmd"], "none");
    assert!(start.elapsed() < Duration::from_secs(1));
}

#[test]
fn a_saved_state_is_used_on_the_mac_that_has_it() {
    let page = Window::with_friends(&[], &['a', 'b']);
    page.has_more_room('b');
    assert_eq!(page.script_asks(1, Some('a'), None)["name"], "Asha's Apple M2, 8 GB");
    page.gateway_says(r#"{"event":"room","ask":9}"#);
    wait_until("it knows the room", || {
        page.gateway_heard()
            .iter()
            .any(|line| line["rooms_gb"].as_array().is_some_and(|rooms| rooms.contains(&12.0.into())))
    });
    let gone = page.script_asks(2, Some('c'), None);
    assert_eq!(gone["why"], "The Mac that has this saved state isn't in PostLab any more.");
}

/// The Macs of its other runs are left out, and one that's only busy is worth waiting for.
#[test]
fn a_script_with_several_runs_waits_for_a_mac() {
    let page = Window::with_friends(&[], &['a', 'b', 'c']);
    page.says('b', |mac| mac.busy = true);
    page.says('c', |mac| mac.max_model_gb = 0.5);
    wait_until("they've said so", || {
        let hosts = shown!(page, Hosts);
        let small = |host: &&HostView| host.specs.as_ref().is_some_and(|specs| specs.max_model_gb == 0.5);
        hosts.iter().any(|host| host.status == "Training") && hosts.iter().filter(small).count() == 1
    });
    let ask = |ask: u32, taken: &[String], not_on: &[String]| {
        page.gateway_says(
            &serde_json::json!({
                "event": "need_mac", "ask": ask, "id": "j_2", "name": null, "base_model": MODELS[1].id,
                "only": null, "refused": null, "taken": taken, "not_on": not_on,
            })
            .to_string(),
        );
        let answer = || page.gateway_heard().into_iter().find(|line| line["ask"] == ask);
        wait_until("it's answered", || answer().is_some());
        answer().unwrap()
    };
    assert_eq!(page.script_asks(1, None, None)["name"], "Asha's Apple M2, 8 GB");
    let busy = ask(2, &[page.mac('a')], &[]);
    assert_eq!((&busy["cmd"], &busy["wait"]), (&"none".into(), &true.into()));
    let why = busy["why"].as_str().unwrap();
    assert!(why.contains("Asha's Apple M2, 8 GB: has another run of yours. Ben's"), "{why}");
    let never = ask(3, &[], &[page.mac('a'), page.mac('b')]);
    assert_eq!((&never["cmd"], &never["wait"]), (&"none".into(), &false.into()));
}

/// None of them has room for a 32B, so the run hears of all that could hold some of it.
#[test]
fn a_model_too_big_for_every_mac_is_offered_all_of_them() {
    let page = Window::with_friends(&[], &['a', 'b', 'c']);
    page.says('b', |mac| mac.busy = true);
    let training = || shown!(page, Hosts).iter().any(|host| host.status == "Training");
    wait_until("it's busy", training);
    let ask = |ask: u32, base_model: &str, not_on: &[String]| {
        page.gateway_says(
            &serde_json::json!({
                "event": "need_mac", "ask": ask, "id": "j_3", "name": null, "base_model": base_model,
                "only": null, "refused": null, "taken": [], "not_on": not_on,
            })
            .to_string(),
        );
        let answer = || page.gateway_heard().into_iter().find(|line| line["ask"] == ask);
        wait_until("it's answered", || answer().is_some());
        answer().unwrap()
    };
    let big = "unsloth/Qwen3-32B-bnb-4bit";
    let answer = ask(1, big, &[]);
    assert_eq!((&answer["cmd"], &answer["wait"]), (&"none".into(), &false.into()));
    let macs = answer["together"].as_array().unwrap();
    assert_eq!(macs.iter().filter(|mac| mac["free"] == true).count(), 2);
    assert!(macs.len() == 3 && macs.iter().all(|mac| mac["facts"]["room_gb"] == 6.0 && mac["key"].is_string()));
    assert_eq!(ask(2, big, &[page.mac('a')])["together"].as_array().unwrap().len(), 2);
    // This Mac could hold some too, once the user says so, and only for that run.
    assert!(answer["own"].is_null(), "it isn't lent, so its engine isn't running");
    page.app.set_sharing(true, true);
    wait_until("this Mac is lent", || shown!(page, Share).title == "Ready for a job");
    let own = ask(4, big, &[]);
    assert_eq!((&own["own"]["name"], &own["own"]["free"]), (&"This Mac".into(), &true.into()));
    assert_eq!((&own["own"]["facts"]["room_gb"], &own["own_allowed"]), (&6.0.into(), &false.into()));
    page.app.use_this_mac("another run");
    assert_eq!(ask(5, big, &[])["own_allowed"], false);
    page.app.use_this_mac("j_3");
    assert_eq!(ask(6, big, &[])["own_allowed"], true);
    // It would fit each of them alone, but their owners' apps have the memory, and may keep it.
    for mac in ['a', 'c'] {
        page.says(mac, |mac| mac.room_gb = 1.0);
    }
    let mut number = 100;
    wait_until("both are full", || {
        number += 1;
        let full = ask(number, MODELS[1].id, &[page.mac('b')]);
        full["cmd"] == "none" && full["together"].as_array().unwrap().len() == 2 && full["wait"] == true
    });
    // Its Mac is only busy, so it isn't shared out.
    let fits = ask(3, MODELS[1].id, &[page.mac('a'), page.mac('c')]);
    assert_eq!((&fits["wait"], fits["together"].as_array().unwrap().len()), (&true.into(), 0));
}

#[test]
fn a_run_from_code_opens_itself_and_can_be_stopped() {
    let page = Window::with_friends(&[], &['a']);
    page.script_asks(1, None, None);
    page.run_goes('a', &[STARTED, SESSION, r#"{"event":"held_out","step":0,"loss":2.33,"tokens":604}"#, STEP]);
    wait_until("it's on screen", || page.job().is_some_and(|job| job.step == 1));
    let job = page.job().unwrap();
    assert!(job.is_code && job.running && job.total_steps.is_none());
    assert_eq!(
        (job.name.as_deref(), job.loss, job.held_out.as_slice()),
        (Some("my first"), Some(2.5), &[(0, 2.33)][..])
    );
    assert!(page.app.quit_warning().unwrap().contains("script"));
    page.app.cancel_job("j_run");
    wait_until("the gateway was told", || {
        page.gateway_heard().last() == Some(&serde_json::json!({"cmd": "stop", "id": "j_run"}))
    });
    page.run_goes('a', &[r#"{"event":"cancelled","step":1,"why":"You stopped this run in PostLab."}"#]);
    page.app.open_job(Some("j_run".into()));
    wait_until("it says so", || page.job().is_some_and(|job| job.status == "Stopped by you"));
    assert_eq!(page.app.quit_warning(), None);
    wait_until("the list too", || shown!(page, Jobs)[0].status == "Stopped by you");
}

/// It's getting ready, and then every Mac says no: it has a name and a time all along.
#[test]
fn a_run_without_a_mac_is_shown_with_its_name() {
    let page = Window::with_friends(&[], &['a']);
    let folder = AppPaths::new(&page.dir.join("home")).rent_jobs().join("j_run");
    std::fs::create_dir_all(&folder).unwrap();
    // As `gateway/journal.py` writes it before a Mac has the run.
    let about = r#"{"job_id":"j_run","source":"code","created_at":"2026-12-29T10:00:00Z","training_run_id":"calm-lark-1","name":"Chat · calm-lark","base_model":"Qwen/Qwen3-0.6B"}"#;
    std::fs::write(folder.join("job.json"), about).unwrap();
    std::fs::write(folder.join("progress.jsonl"), "").unwrap();
    wait_until("scripts can connect", || shown!(page, App).scripts.ready);
    page.gateway_says(r#"{"event":"run","id":"j_run"}"#);
    wait_until("it's on screen", || page.job().is_some_and(|job| job.running));
    let named = |job: JobView| (job.name, job.host_name, job.created_at > 0.0, job.is_code);
    let expected = (Some("Chat · calm-lark".to_string()), String::new(), true, true);
    assert_eq!(named(page.job().unwrap()), expected);

    let no = r#"{"event":"error","code":"no_mac","message":"No Mac could take this job."}"#;
    std::fs::write(folder.join("progress.jsonl"), format!("{no}\n")).unwrap();
    page.gateway_says(&format!(r#"{{"event":"progress","id":"j_run","progress":{no}}}"#));
    wait_until("it's over", || page.job().is_some_and(|job| job.status == "Failed"));
    assert_eq!(named(page.job().unwrap()), expected);
    wait_until("it's in the list", || shown!(page, Jobs).first().is_some_and(|job| job.status == "Failed"));
    let row = shown!(page, Jobs)[0].clone();
    assert_eq!((row.name.as_deref(), row.host.as_str()), (Some("Chat · calm-lark"), ""));
}

#[test]
fn a_done_run_can_be_tried_and_its_mac_is_already_free() {
    let page = Window::with_friends(&[], &['a']);
    page.script_asks(1, None, None);
    let done = r#"{"event":"done","session_id":"s_1","sampler_path":"postlab://s_1/sampler_weights/final","why":"The script ended."}"#;
    page.run_goes('a', &[STARTED, SESSION, STEP, done]);
    wait_until("it's done", || page.job().is_some_and(|job| job.done && job.result.is_some_and(|r| r.can_try)));
    assert!(page.job().unwrap().result.unwrap().text.contains("free again"));
    page.app.open_chat("j_run").unwrap();
    wait_until("the chat started", || recorded(&page.dir, ".chat").contains("--sampler-path postlab://s_1/"));
}

#[test]
fn a_run_goes_with_its_gateway_and_frees_its_mac() {
    let page = Window::with_friends(&[], &['a']);
    page.script_asks(1, None, None);
    page.run_goes('a', &[STARTED, SESSION, STEP]);
    wait_until("it's on screen", || page.job().is_some_and(|job| job.step == 1));
    page.gateway_says("crash");
    wait_up_to(Duration::from_secs(12), "the Mac was freed", || {
        recorded(&page.dir, ".close").contains("--session s_1 --keep-saved")
    });
    wait_until("scripts can connect again", || shown!(page, App).scripts.ready);
    assert_eq!(shown!(page, Jobs)[0].status, "Stopped");
}

#[test]
fn a_cut_off_recipe_is_continued_with_the_python_it_ran_with() {
    let page = Window::new(&[]);
    let rent = page.dir.join("home/Library/Application Support/PostLab/rent");
    let (job, run) = (rent.join("jobs/j_run"), rent.join("runs/calm-lark-1"));
    std::fs::create_dir_all(&job).unwrap();
    std::fs::create_dir_all(&run).unwrap();
    let about = r#"{"job_id":"j_run","source":"code","created_at":"2026-12-29T10:00:00Z","name":"Chat","base_model":"m","host_name":"Studio","training_run_id":"calm-lark-1","seed":7}"#;
    std::fs::write(job.join("job.json"), about).unwrap();
    std::fs::write(
        job.join("progress.jsonl"),
        "{\"event\":\"error\",\"code\":\"on_battery\",\"message\":\"Unplugged.\"}\n",
    )
    .unwrap();
    std::fs::write(run.join("run.json"), r#"{"status":"failed","state":null}"#).unwrap();
    std::fs::write(run.join("run.log"), "step 3/9 loss=1.2\n").unwrap();
    let python = page.dir.join("python");
    std::fs::write(
        &python,
        format!(
            "#!/bin/sh\necho \"$@\" > '{}'\necho 'PostLab isn'\\''t open.' >&2\nexit $(cat '{}')\n",
            page.dir.join("asked").display(),
            page.dir.join("code").display()
        ),
    )
    .unwrap();
    std::process::Command::new("chmod").arg("+x").arg(&python).status().unwrap();
    std::fs::write(run.join("python"), python.display().to_string()).unwrap();

    page.app.open_job(Some("j_run".into()));
    wait_until("the page has it", || page.job().is_some());
    let shown = page.job().unwrap();
    assert_eq!((shown.status, shown.seed, shown.recipe_run.as_deref()), ("Cut off", Some(7.0), Some("calm-lark-1")));
    assert!(shown.carry_on.unwrap().can);
    assert_eq!(page.app.log_tail(LogName::Job), "step 3/9 loss=1.2");

    std::fs::write(page.dir.join("code"), "1").unwrap();
    assert_eq!(page.app.continue_job("j_run"), Err("PostLab isn't open.".into()));
    std::fs::write(page.dir.join("code"), "0").unwrap();
    assert_eq!(page.app.continue_job("j_run"), Ok(()));
    let asked = std::fs::read_to_string(page.dir.join("asked")).unwrap();
    assert_eq!(asked.trim(), "-m postlab.training.cli run resume calm-lark-1");
    assert!(page.app.continue_job("j_other").is_err());
}

// Connections

fn act(page: &Window, action: serde_json::Value) -> Result<(), String> {
    page.app.act(serde_json::from_value(action).unwrap())
}

fn says(action: &str) -> serde_json::Value {
    serde_json::json!({ "do": action })
}

fn about(action: &str, person: &str) -> serde_json::Value {
    serde_json::json!({ "do": action, "person": person })
}

/// Each with PostLab, on its Network page, and a wire between them.
fn wired(names: &[Option<&str>]) -> (Wire, Vec<Window>) {
    let wire = Wire::new();
    let open = |name: &Option<&str>| {
        let settings = Settings::in_memory(quiet());
        let page = Window::build(&[], SetupConfig::NotNeeded, settings, false, *name);
        page.begin(Page::Network, true);
        let key = || page.keys.get("link-identity").unwrap();
        wait_until("it has its ID", || key().is_some());
        wire.app(Key::of(&key().unwrap()).unwrap().id(), page.dir.0.clone());
        page
    };
    let pages = names.iter().map(open).collect();
    (wire, pages)
}

#[test]
fn a_connections_macs_are_hosts_and_may_use_this_one_until_it_ends() {
    let page = Window::new(&[]);
    page.begin(Page::Network, true);
    let connections = page.app.connections();
    let told = || page.client.people.lock().unwrap().last().cloned();
    wait_until("nobody may use this Mac yet", || told().is_some_and(|people| people.is_empty()));
    assert!(recorded(&page.dir, ".engine").contains("--connections"));

    let (rahul, priya) = (World::now().person("Rahul"), World::now().person("Priya"));
    let wire = Wire::new();
    wire.app(Key::of(&page.keys.get("link-identity").unwrap().unwrap()).unwrap().id(), page.dir.0.clone());
    [&rahul, &priya].iter().for_each(|person| wire.person(person));
    let link = page.app.invite().unwrap();
    assert!(shown!(page, Hosts).is_empty() && told().unwrap().is_empty());
    rahul.list.connect(&link).unwrap();
    wait_until("his Mac is there", || {
        shown!(page, Hosts).iter().any(|h| h.name == "Rahul's Apple M2, 8 GB" && h.can_take_jobs)
    });
    // Somebody else's, of the same kind: it isn't "(2)" of anything.
    priya.list.connect(&page.app.invite().unwrap()).unwrap();
    wait_until("both are there", || {
        let names: Vec<_> = shown!(page, Hosts).into_iter().map(|host| host.name).collect();
        names == ["Rahul's Apple M2, 8 GB", "Priya's Apple M2, 8 GB"]
    });
    connections.disconnect(&priya.id()).unwrap();
    wait_until("only his is left", || shown!(page, Hosts).len() == 1);
    let (uses, id) = (rahul.mac().to_string(), rahul.id());
    wait_until("and he may use this one", || {
        told().is_some_and(|people| people == [(uses.clone(), id.to_string())].into())
    });
    wait_until("his hears that he can", || page.told_to(&rahul).is_some_and(|mac| !mac.busy));
    page.app.set_sharing(false, true);
    wait_until("and that he can't", || page.told_to(&rahul).is_none());
    page.app.set_sharing(true, true);
    wait_until("both know that they're connected", || rahul.list.connections().len() == 1);
    wait_until("nothing is on its way", || connections.letters().is_empty());

    // He turns his off, and then it ends.
    page.say_of(&rahul, serde_json::json!({"event": "state", "state": null}));
    wait_until("his is off", || shown!(page, Hosts).first().is_some_and(|host| host.status == "Offline"));
    connections.disconnect(&id).unwrap();
    wait_until("nothing of it is left", || {
        shown!(page, Hosts).is_empty() && told().is_some_and(|people| people.is_empty())
    });
    wait_until("and he knows", || rahul.list.connections().is_empty());
    let all = page.all.lock().unwrap().clone();
    assert!(!all.contains(&page.keys.get("person").unwrap().unwrap()));
}

/// Two people, each with PostLab, as the page has it.
#[test]
fn two_people_connect_from_the_page() {
    let (_wire, pages) = wired(&[Some("Srujan"), Some("Rahul"), Some("Eve")]);
    let [you, rahul, eve] = &pages[..] else { panic!() };
    let link = you.app.invite().unwrap();
    assert!(link.starts_with("https://example.test/connect/#1."), "{link}");
    let cancelled = you.app.invite().unwrap();
    wait_until("both links are there", || shown!(you, Network).invitations.len() == 2);
    let view = shown!(you, Network);
    assert_eq!((view.name.as_str(), view.problem, view.idle), ("Srujan", None, 0));
    let (newest, first) = (&view.invitations[0], &view.invitations[1]);
    assert_eq!((&newest.link, &first.link), (&cancelled, &link));
    assert_eq!(first.until - first.made, 7.0 * 24.0 * 3600.0 * 1000.0);
    act(you, serde_json::json!({ "do": "cancelInvitation", "id": newest.id })).unwrap();
    wait_until("one is left", || shown!(you, Network).invitations.len() == 1);

    // Your own link, and one that was cut off: it says so in place of the question.
    let problem = |page: &Window| shown!(page, Network).asking.and_then(|asking| asking.problem);
    you.app.open_link(&link);
    wait_until("it's yours", || problem(you).is_some_and(|why| why.contains("your own")));
    act(you, says("closeLink")).unwrap();
    rahul.app.open_link(&link[..60]);
    wait_until("it says so", || problem(rahul).is_some_and(|why| why.contains("isn't complete")));
    act(rahul, says("closeLink")).unwrap();

    rahul.app.open_link(&link.replace("https://example.test/connect/", "postlab://connect"));
    wait_until("it asks", || {
        shown!(rahul, Network).asking == Some(AskingView { name: "Srujan".into(), adds_mac: false, problem: None })
    });
    act(rahul, says("connect")).unwrap();
    wait_until("you're connected, and see his Mac", || {
        let view = shown!(you, Network);
        view.people.len() == 1 && view.idle == 1 && view.people[0].macs == [shown!(you, Hosts)[0].id.clone()]
    });
    wait_until("so does he", || shown!(rahul, Network).people.iter().any(|person| person.name == "Srujan"));
    let view = shown!(rahul, Network);
    assert!(view.waiting.is_empty() && view.asking.is_none());
    let view = shown!(you, Network);
    assert!(view.invitations.is_empty() && view.people[0].your_run.is_none());
    let person = view.people[0].person.clone();
    wait_until("and macOS can say so", || {
        let news = shown!(you, Menu).network;
        news.len() == 1 && news[0].id == person && news[0].title == "Rahul is connected"
    });
    rahul.app.open_link(&link);
    wait_until("once is enough", || problem(rahul) == Some("You're connected with Srujan already.".into()));

    // The same link, and the cancelled one, for somebody else.
    for (link, why) in [(&link, "was already used"), (&cancelled, "has ended")] {
        eve.app.open_link(link);
        act(eve, says("connect")).unwrap();
        wait_until("she's told", || {
            let waiting = shown!(eve, Network).waiting;
            let why = format!("This invitation {why}. Ask Srujan for a new one.");
            waiting.len() == 1 && waiting[0].problem.as_ref() == Some(&why)
        });
        act(eve, about("stopWaiting", &shown!(eve, Network).waiting[0].person)).unwrap();
        wait_until("it's cleared away", || shown!(eve, Network).waiting.is_empty());
    }

    act(you, about("disconnect", &person)).unwrap();
    wait_until("nobody is left", || shown!(you, Network).people.is_empty() && shown!(you, Hosts).is_empty());
    wait_until("on his side too", || shown!(rahul, Network).people.is_empty());
}

/// One person's two Macs, as their pages have it.
#[test]
fn another_mac_is_added_from_the_page() {
    let (_wire, pages) = wired(&[Some("Srujan"), None]);
    let [main, mini] = &pages[..] else { panic!() };
    act(main, says("addMac")).unwrap();
    wait_until("there's a link", || shown!(main, Network).adding.is_some());
    let AddingView { link, until } = shown!(main, Network).adding.unwrap();
    assert!(link.starts_with("https://example.test/connect/#mac1.") && until > 1.7e12, "{link}");
    main.app.open_link(&link);
    wait_until("not here", || {
        let asking = shown!(main, Network).asking;
        asking.is_some_and(|asking| asking.problem == Some("Open this link on your other Mac.".into()))
    });

    mini.app.open_link(&link);
    wait_until("it asks", || shown!(mini, Network).asking.is_some_and(|asking| asking.adds_mac));
    act(mini, says("connect")).unwrap(); // without a name
    wait_until("the main Mac has it", || {
        let view = shown!(main, Network);
        view.adding.is_none() && view.my_macs.len() == 1 && view.idle == 1
    });
    let mac = shown!(main, Network).my_macs[0].clone();
    assert_eq!(mac.host, shown!(main, Hosts)[0].id);
    let person = mac.person.unwrap();
    wait_until("and macOS can say so", || {
        let news = shown!(main, Menu).network;
        news.len() == 1 && news[0].id == person && news[0].title.ends_with("is now one of your Macs")
    });
    wait_until("it follows the main Mac", || {
        let view = shown!(mini, Network);
        !view.is_main && view.joining.is_none() && view.my_macs.len() == 1 && view.idle == 1
    });
    let view = shown!(mini, Network);
    assert!(view.my_macs[0].person.is_none() && view.name == "Srujan");
    assert!(shown!(mini, Menu).network.is_empty());
    assert!(mini.app.invite().unwrap_err().contains("main Mac"));

    act(main, about("removeMac", &person)).unwrap();
    wait_until("it's gone", || shown!(main, Network).my_macs.is_empty() && shown!(main, Hosts).is_empty());
    wait_until("and on its own", || shown!(mini, Network).is_main && shown!(mini, Hosts).is_empty());
}

#[test]
fn a_running_run_is_named_with_the_person_whose_mac_it_is_on() {
    let page = Window::with_friends(&[], &['a', 'b']);
    page.script_asks(1, None, None);
    page.run_goes('b', &[STARTED, SESSION, STEP]);
    wait_until("it's named", || {
        let people = shown!(page, Network).people;
        people.iter().map(|person| person.your_run.as_deref()).collect::<Vec<_>>() == [None, Some("my first")]
    });
    page.says('b', |info| (info.busy, info.yours) = (true, true));
    wait_until("its Mac says so too", || {
        shown!(page, Hosts).iter().map(|h| h.yours).collect::<Vec<_>>() == [false, true]
    });
}

#[test]
fn everybody_has_a_name_before_they_say_one() {
    let page = Window::build(&[], SetupConfig::NotNeeded, Settings::in_memory(quiet()), false, None);
    wait_until("it's the account's", || shown!(page, Network).name == "Srujan Rao");
    page.app.invite().unwrap();
    page.app.set_name("Srujan").unwrap();
    wait_until("it's changed", || shown!(page, Network).name == "Srujan");
}
