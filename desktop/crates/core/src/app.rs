//! All of PostLab behind its window: the models put together, what the page may ask for, and what
//! it's sent (`view`). The page holds nothing of its own, so it can be reloaded at any time.

use std::collections::{BTreeMap, BTreeSet, HashMap};
use std::path::{Path, PathBuf};
use std::sync::mpsc::{self, RecvTimeoutError, SyncSender};
use std::sync::{Arc, Mutex, MutexGuard, Weak};
use std::thread;
use std::time::{Duration, Instant};

use serde::{Deserialize, Serialize};
use serde_json::{Value, json};
use time::OffsetDateTime;

use crate::applog;
use crate::card::fitting_name;
use crate::connections::{self, Connections, Opened, Taken, system_clock};
use crate::events::ProgressEvent;
use crate::gateway::{self, CouldShare, Desk, Facts, Found, Gateway, NeedHelper, NeedMac, NotFound};
use crate::habits::Habits;
use crate::helpers::{Changed, Helpers};
use crate::hosts::{HostConnection, HostInfo, HostStatus, Hosts, PathKind, SavedHost};
use crate::identity::Id;
use crate::jobs::{Finished, HOST_KEEPS_FOR, Job, Jobs, Phase, Trend};
use crate::keyfile;
use crate::launcher::{Env, Mode, PythonLauncher};
use crate::link::Links;
use crate::login::LoginItem;
use crate::mail::{Carrier, Mail};
use crate::on_disk;
use crate::paths::AppPaths;
use crate::pick::{self, Candidate, Cant, Need};
use crate::platform;
use crate::power::{PowerSource, PowerState, SleepBlocker};
use crate::process::ProcessRunner;
use crate::report::{self, Names, Part as ReportPart};
use crate::run_page::{self, thinned};
use crate::secrets::{Keychain, Secrets};
use crate::settings::{Page, Settings};
use crate::setup::{self, Bundle, Layout, Setup, Stamp, Step};
use crate::sharing::{EngineClient, ForConnections, LocalEngine, Parts as SharingParts, Reach, Sharing, Status};
use crate::spare::{self, Spare};
use crate::speeds::Speeds;
use crate::sync::LockExt;
use crate::tryit::{TryIt, TryItTarget};
use crate::update::{InTheWay, Now, Update};
use crate::view::*;
use crate::window::{Screen, quit_warning};
use crate::words::model_name;

/// How long until a host is asked again to forget a job, when it couldn't.
const AGAIN_AFTER: Duration = Duration::from_secs(15);
/// Changes this close together are sent as one.
const SEND_EVERY: Duration = Duration::from_millis(33);
/// How long a script waits for the first Macs to be heard from, when PostLab has only just started.
const CONNECT_WITHIN: Duration = Duration::from_secs(20);
/// And for a Mac to say that our last run there is over.
const FREE_WITHIN: Duration = Duration::from_secs(3);
/// Until every Mac that's there has been heard from.
const LOOK_EVERY: Duration = Duration::from_secs(1);
/// Enough for any screen, and a run can have 10,000 steps.
const MOST_POINTS: usize = 1000;

/// `page/`, on GitHub Pages.
const LINK_PAGE: &str = "https://sruj75.github.io/postlab/connect/";

pub type DeviceName = Arc<dyn Fn() -> Option<String> + Send + Sync>;

/// Everything `App` is made of. Tests put fakes in.
pub struct Config {
    pub helpers: Helpers,
    pub paths: AppPaths,
    pub settings: Settings,
    pub keys: Arc<dyn Secrets>,
    pub setup: SetupConfig,
    /// What `pip` puts in the user's own Python: the app's wheel, or the repo's project.
    pub package: PathBuf,
    pub version: String,
    /// The page behind my links, without what comes after the `#`.
    pub link_page: String,
    /// What macOS calls this Mac, asked at the start and after every sleep.
    pub device: DeviceName,
    pub engine: Arc<dyn EngineClient>,
    pub power: Arc<dyn PowerSource>,
    pub sleep: Arc<dyn SleepBlocker>,
    pub spare: Arc<dyn Spare>,
    pub chip: String,
    pub macos: String,
    pub memory_gb: f64,
    /// None for a copy that shouldn't open at login.
    pub login: Option<LoginItem>,
    /// Wait with setup and sharing until `release`: there may be a new version first.
    pub held: bool,
}

pub enum SetupConfig {
    /// Dev mode: Python comes from the repo.
    NotNeeded,
    Needed {
        layout: Layout,
        expected: Stamp,
        steps: Vec<Step>,
    },
    /// The app itself is incomplete, and why.
    Impossible(String),
}

impl Config {
    /// The real thing. `resources` and `uv` are inside the app.
    pub fn real(home: &Path, env: Env, resources: &Path, uv: PathBuf, bundle_id: &str, version: &str) -> Self {
        let paths = AppPaths::new(home);
        // Python's HOME is the app's own, also in a check build with another home, so its files
        // never land among the installed PostLab's.
        let mut base_env = env;
        base_env.insert("HOME".into(), home.display().to_string());
        let layout = Layout { root: paths.runtime() };
        let dev = Mode::from_env(&base_env, Some(&uv).filter(|uv| platform::is_executable(uv)).map(PathBuf::as_path));
        let (setup, package) = match &dev {
            Some(Mode::Dev { project, .. }) => (SetupConfig::NotNeeded, project.clone()),
            _ => {
                let bundle = Bundle::find(uv, resources);
                let package = bundle.as_ref().map(|bundle| bundle.wheel.clone()).unwrap_or_default();
                (setup_config(&layout, bundle, &paths, version), package)
            }
        };
        let mode = dev.unwrap_or_else(|| Mode::Runtime { python: layout.venv_python() });
        let launcher = PythonLauncher { mode, parent_pid: std::process::id(), base_env };
        let logs = paths.clone();
        Self {
            helpers: Helpers {
                runner: ProcessRunner::default(),
                command: Arc::new(move |module, args| launcher.command(module, &args, Some(logs.log(module)))),
                run_dir: paths.run(),
            },
            settings: Settings::open(paths.settings()),
            keys: Arc::new(Keychain::new(bundle_id)), // so a check build keeps its own keys
            setup,
            package,
            version: version.into(),
            link_page: LINK_PAGE.into(),
            device: Arc::new(platform::device_name),
            engine: Arc::new(LocalEngine),
            power: Arc::new(platform::SystemPower),
            sleep: Arc::new(platform::SystemSleep::new("PostLab training")),
            spare: Arc::new(platform::SystemSpare),
            chip: platform::chip(),
            macos: platform::os_number(),
            memory_gb: platform::memory_gb(),
            login: None, // main.rs knows where the app is
            held: false,
            paths,
        }
    }
}

fn for_sharing(connections: &Arc<Connections>) -> ForConnections {
    let connections = connections.clone();
    ForConnections {
        people: Arc::new(move || {
            connections.people().iter().map(|(mac, person)| (mac.to_string(), person.to_string())).collect()
        }),
    }
}

fn setup_config(layout: &Layout, bundle: Option<Bundle>, paths: &AppPaths, version: &str) -> SetupConfig {
    let Some(bundle) = bundle else {
        return SetupConfig::Impossible("it's missing its Python files".into());
    };
    match setup::sha256(&bundle.wheel) {
        Ok(wheel_sha256) => SetupConfig::Needed {
            steps: setup::plan(layout, &bundle, paths, &wheel_sha256),
            expected: Stamp { app_version: version.into(), wheel_sha256 },
            layout: layout.clone(),
        },
        Err(e) => SetupConfig::Impossible(format!("its Python files can't be read ({e})")),
    }
}

/// A question the menu bar can bring up in the window.
#[derive(Clone, Copy, Debug, PartialEq, Eq, Serialize)]
#[cfg_attr(test, derive(ts_rs::TS), ts(export, export_to = "core.ts"))]
#[serde(rename_all = "camelCase")]
pub enum Ask {
    StopSharing,
    StopJob,
    /// Not a question: what "Copy report" copies.
    Report,
}

#[derive(Clone, Copy, Debug, PartialEq, Deserialize)]
#[cfg_attr(test, derive(ts_rs::TS), ts(export, export_to = "core.ts"))]
#[serde(rename_all = "camelCase")]
pub enum LogName {
    Job,
    Engine,
}

#[derive(Clone)]
pub struct App(Arc<Inner>);

struct Inner {
    helpers: Helpers,
    paths: AppPaths,
    settings: Settings,
    package: PathBuf,
    version: String,
    chip: String,
    macos: String,
    memory_gb: f64,
    setup: Option<Setup>,
    broken: Option<String>,
    links: Arc<Links>,
    hosts: Hosts,
    /// The people this Mac is connected with.
    connections: Arc<Connections>,
    /// What carries their letters.
    mail: Arc<Mail>,
    link_page: String,
    jobs: Jobs,
    speeds: Speeds,
    hugging_face: PathBuf,
    gateway: Gateway,
    sharing: Sharing,
    /// Runs of the user's own that may use this Mac too.
    own_mac_for: Mutex<BTreeSet<String>>,
    login: Option<LoginItem>,
    ui: Mutex<Ui>,
    changed: Changed,
    /// A job may have left something on a host that can be reached now.
    tidy: SyncSender<()>,
}

/// What only the window needs: what's open and in progress.
#[derive(Default)]
struct Ui {
    visible: bool,
    held: bool,
    resumed: bool,
    update: Update,
    ask: Option<Ask>,
    asking: Option<Asking>,
    open_job: Option<String>,
    /// The open job as read from its files, unless it's the running one.
    replay: Option<Job>,
    chat: Option<(String, TryIt)>,
    finishing: Option<String>,
    finish_problem: Option<(String, String)>,
}

/// Somebody's link was opened.
struct Asking {
    name: String,
    /// The link, or what's wrong with it.
    link: Result<String, String>,
}

impl App {
    /// `send` gets each part that has changed, on a thread of its own.
    pub fn new(config: Config, send: impl FnMut(Part) + Send + 'static) -> Self {
        let Config { helpers, paths, settings, keys, version, memory_gb, device, .. } = config;
        keyfile::sweep(&helpers.run_dir); // left behind only if the app crashed
        let (wake, woken) = mpsc::sync_channel(1);
        let (tidy, untidy) = mpsc::sync_channel(1);
        let changed: Changed = Arc::new(move || {
            let _ = wake.try_send(()); // full: a look at everything is due already
        });
        let (setup, broken) = match config.setup {
            SetupConfig::NotNeeded => (None, None),
            SetupConfig::Impossible(why) => (None, Some(why)),
            SetupConfig::Needed { layout, expected, steps } => {
                let runner = helpers.runner.clone();
                (Some(Setup::new(runner, layout, expected, steps, paths.setup_log(), changed.clone())), None)
            }
        };
        let links = Arc::new(Links::new(helpers.clone(), keys.clone(), changed.clone()));
        let book = Some(paths.connections());
        let called = device();
        let connections = Connections::open(book, keys.clone(), system_clock(), changed.clone(), called.as_deref());
        let connections = Arc::new(connections);
        follow_name(&connections, &device);
        let carrier: Weak<dyn Carrier> = Arc::<Links>::downgrade(&links);
        let mail = Arc::new(Mail::new(connections.clone(), carrier));
        let post = Arc::downgrade(&mail);
        links.on_post(move |news| post.upgrade().into_iter().for_each(|mail| mail.take(news.clone())));
        let (for_sleep, for_name) = (links.clone(), connections.clone());
        config.power.watch_sleep(Box::new(move |asleep| {
            if asleep {
                return for_sleep.sleep();
            }
            for_sleep.wake();
            follow_name(&for_name, &device);
        }));
        let sharing = Sharing::new(SharingParts {
            connections: for_sharing(&connections),
            helpers: helpers.clone(),
            keys: keys.clone(),
            settings: settings.clone(),
            memory_gb,
            client: config.engine,
            power: config.power,
            sleep: config.sleep,
            spare: config.spare,
            habits: Habits::new(paths.support.join("habits.json")),
            look_every: spare::LOOK_EVERY,
            offline_after: Duration::from_secs(15),
            changed: changed.clone(),
        });
        let app = Self(Arc::new(Inner {
            gateway: Gateway::new(helpers.clone(), &paths, changed.clone()),
            hosts: Hosts::new(settings.clone(), links.clone(), changed.clone()),
            connections,
            mail,
            link_page: config.link_page,
            speeds: Speeds::new(paths.support.join("speeds.json")),
            hugging_face: on_disk::hugging_face(&paths.home),
            jobs: Jobs::new(helpers.clone(), paths.rent_jobs(), changed.clone()),
            own_mac_for: Mutex::default(),
            login: config.login,
            ui: Mutex::new(Ui { visible: true, held: config.held, ..Ui::default() }),
            package: config.package,
            chip: config.chip,
            macos: config.macos,
            helpers,
            paths,
            settings,
            version,
            memory_gb,
            setup,
            broken,
            links,
            sharing,
            changed,
            tidy,
        }));
        app.keep_sending(woken, send);
        app.keep_hosts_tidy(untidy);
        if config.held {
            (app.0.changed)()
        } else {
            app.release()
        }
        app
    }

    fn keep_sending(&self, woken: mpsc::Receiver<()>, mut send: impl FnMut(Part) + Send + 'static) {
        let weak = Arc::downgrade(&self.0);
        thread::spawn(move || {
            let (mut sent, mut started) = (Vec::<Part>::new(), false);
            let (mut left, mut hears_more) = (Vec::new(), false);
            loop {
                // Nothing happens when the last Mac could have been heard from, so that's looked for.
                let wait = if hears_more { LOOK_EVERY } else { Duration::MAX };
                if woken.recv_timeout(wait) == Err(RecvTimeoutError::Disconnected) {
                    return;
                }
                let Some(app) = weak.upgrade().map(Self) else { return };
                if !started && app.is_ready() {
                    started = true;
                    app.0.links.start();
                    app.0.gateway.start(Arc::new(ForScripts { app: weak.clone(), searches: Mutex::default() }));
                }
                app.resume();
                app.follow_connections();
                let now_left: Vec<_> = app.0.jobs.past().into_iter().filter_map(|job| job.left_session).collect();
                if app.0.hosts.look() || now_left != left {
                    let _ = app.0.tidy.try_send(()); // full: it's about to look anyway
                }
                left = now_left;
                hears_more = app.0.links.is_new();
                app.0.gateway.tell_macs(app.macs(hears_more));
                let mut parts = app.parts();
                parts.push(Part::Menu(app.menu_view()));
                drop(app);
                for (index, part) in parts.iter().enumerate() {
                    if sent.get(index) != Some(part) {
                        send(part.clone());
                    }
                }
                sent = parts;
                thread::sleep(SEND_EVERY);
            }
        });
    }

    /// Our jobs that failed or were cut off (PostLab crashed, or the Mac was turned off) left their
    /// host busy for nothing, for up to 30 minutes.
    fn keep_hosts_tidy(&self, untidy: mpsc::Receiver<()>) {
        let weak = Arc::downgrade(&self.0);
        thread::spawn(move || {
            while untidy.recv().is_ok() {
                while let Some(freed) = weak.upgrade().map(Self).and_then(|app| app.free_a_host()) {
                    if !freed && untidy.recv_timeout(AGAIN_AFTER) == Err(RecvTimeoutError::Disconnected) {
                        return;
                    }
                }
            }
        });
    }

    /// None: there's nothing left to free that can be reached.
    fn free_a_host(&self) -> Option<bool> {
        let Inner { jobs, hosts, .. } = &*self.0;
        let (job, host, session) = jobs.past().into_iter().find_map(|job| {
            let host = hosts.with_endpoint_id(job.host_id.as_deref()?)?;
            hosts.status(&host.id)?.info()?;
            let session = job.left_session.clone()?;
            Some((job, hosts.connection(&host.id)?, session))
        })?;
        let result = jobs.free(&job, &host, &session);
        applog::note(&format!("closed what the ended job {} left on its host: {result:?}", job.id));
        Some(!matches!(result, Finished::Failed(_)))
    }

    /// Whoever I'm connected with can use this Mac, and theirs are hosts here.
    fn follow_connections(&self) {
        let Inner { connections, hosts, sharing, mail, .. } = &*self.0;
        sharing.tell_people(); // first: whoever is gone from it is refused from now on
        self.tell_about_this_mac();
        hosts.follow_connections(&connections.macs());
        mail.look();
    }

    /// Everybody's Macs hear how this one is doing. Only they hear that the run on it is theirs.
    fn tell_about_this_mac(&self) {
        let Inner { connections, links, sharing, settings, chip, macos, memory_gb, version, .. } = &*self.0;
        let shared = sharing.snapshot();
        let has_gb = if shared.lending { on_disk::models(&self.0.hugging_face) } else { BTreeMap::new() };
        let about = |person: Id| HostInfo {
            chip: chip.clone(),
            memory_gb: *memory_gb,
            macos: macos.clone(),
            busy: shared.has_run(),
            on_battery: shared.power == PowerState::Battery,
            only_on_power: settings.get().only_on_power,
            battery_low: shared.battery_low,
            max_model_gb: sharing.memory_cap_gb(),
            room_gb: shared.offer.room_gb,
            available: shared.offer.available,
            version: version.clone(),
            yours: shared.job.as_ref().is_some_and(|job| job.owner == Some(person.to_string())),
            helping: shared.job.as_ref().is_some_and(|job| job.helping),
            stays: shared.tends.stays,
            helped_h: shared.tends.helped_h,
            has_gb: has_gb.clone(),
        };
        let people = connections.people().into_iter();
        links.know(people.map(|(mac, person)| (mac, shared.lending.then(|| about(person)))).collect());
    }

    pub fn connections(&self) -> &Connections {
        &self.0.connections
    }

    fn ui(&self) -> MutexGuard<'_, Ui> {
        self.0.ui.locked()
    }

    fn change<T>(&self, change: impl FnOnce(&mut Ui) -> T) -> T {
        let result = change(&mut self.ui());
        (self.0.changed)();
        result
    }

    /// Before the app exits: nothing it started stays behind.
    pub fn shut_down(&self) {
        self.0.links.stop();
        self.0.hosts.look(); // so everybody was last there just now
        self.0.helpers.runner.stop_all(Duration::from_secs(2));
    }

    /// What quitting now would lose, as a question. None: just quit.
    pub fn quit_warning(&self) -> Option<&'static str> {
        let sharing = self.0.sharing.snapshot();
        let own = self.0.jobs.current().is_some();
        quit_warning(sharing.has_run(), own)
    }

    // The window

    fn is_ready(&self) -> bool {
        let Inner { setup, broken, .. } = &*self.0;
        broken.is_none() && setup.as_ref().is_none_or(|s| s.phase() == setup::Phase::Ready)
    }

    fn screen(&self) -> Screen {
        Screen::new(self.0.settings.get().started, self.is_ready())
    }

    /// It's settled that this version stays for now, also after an update that didn't work out.
    pub fn release(&self) {
        self.change(|ui| (ui.held, ui.resumed) = (false, false));
        if !self.is_ready() {
            self.start_setup();
        }
    }

    /// Once, when everything's there: sharing as it was left, and opening at login, turned on the
    /// first time only.
    fn resume(&self) {
        if self.screen() != Screen::Home {
            return;
        }
        {
            let mut ui = self.ui();
            if ui.held || std::mem::replace(&mut ui.resumed, true) {
                return;
            }
        }
        self.0.settings.update(|s| s.started = true);
        let settings = self.0.settings.get();
        if settings.sharing {
            self.0.sharing.set_on(true);
        }
        if let Some(login) = self.0.login.as_ref().filter(|_| !settings.login_offered)
            && login.set(true).is_ok()
        {
            self.0.settings.update(|s| s.login_offered = true);
        }
    }

    // Updates

    pub fn show_update(&self, update: Update) {
        self.change(|ui| ui.update = update);
    }

    pub fn in_the_way(&self) -> Option<InTheWay> {
        let sharing = self.0.sharing.snapshot();
        Now {
            friends_job: sharing.has_run(),
            own_job: self.0.jobs.current().is_some(),
            setup: self.0.setup.as_ref().is_some_and(|s| matches!(s.phase(), setup::Phase::Running { .. })),
            window: self.ui().visible,
        }
        .in_the_way()
    }

    /// Right before a new version is put in place. False if a job came in meanwhile. If it isn't put
    /// in place after all, `release` turns sharing on again.
    pub fn stop_for_update(&self) -> bool {
        self.0.sharing.stop_if_idle() && self.0.jobs.current().is_none()
    }

    pub fn set_open_at_login(&self, on: bool) -> Result<(), String> {
        let Some(login) = &self.0.login else { return Ok(()) };
        login.set(on).map_err(|e| format!("Couldn't change that: {e}"))?;
        (self.0.changed)();
        Ok(())
    }

    /// Also again after it failed.
    pub fn start_setup(&self) {
        if let Some(setup) = &self.0.setup {
            setup.start();
        }
    }

    pub fn setup_log(&self) -> Option<PathBuf> {
        self.0.setup.as_ref().map(|setup| setup.log().into())
    }

    pub fn set_visible(&self, visible: bool) {
        self.ui().visible = visible;
    }

    pub fn is_visible(&self) -> bool {
        self.ui().visible
    }

    /// Jobs opens the running job, or the list if there are several or none.
    pub fn show_page(&self, page: Page) {
        let running = self.0.jobs.current().filter(|_| self.0.jobs.running_count() == 1);
        self.open(page, running.map(|job| job.id).filter(|_| page == Page::Jobs));
    }

    /// None shows the list.
    pub fn open_job(&self, id: Option<String>) {
        self.open(Page::Jobs, id);
    }

    fn open(&self, page: Page, job: Option<String>) {
        self.0.jobs.reload(); // folders may have been moved since
        self.0.settings.update(|s| s.page = page);
        let replay = job.as_deref().and_then(|id| self.0.jobs.job(id));
        self.change(|ui| {
            if ui.open_job != job {
                Self::close_chat_of(ui);
            }
            ui.finish_problem = None;
            (ui.open_job, ui.replay) = (job, replay);
        });
    }

    /// Asked from the menu bar: the page shows the question.
    pub fn ask(&self, ask: Ask) {
        if ask != Ask::Report {
            self.0.settings.update(|s| s.page = Page::Share);
        }
        self.change(|ui| ui.ask = Some(ask));
    }

    pub fn stop_asking(&self) {
        self.change(|ui| ui.ask = None);
    }

    /// The end of today's log, as the helpers wrote it.
    pub fn log_tail(&self, name: LogName) -> String {
        report::end_of(&self.0.paths.log(match name {
            LogName::Job => "postlab.gateway",
            LogName::Engine => "postlab.engine",
        }))
    }

    /// For whoever helps with a problem. It's shown first, and only the user sends it.
    pub fn report(&self) -> String {
        let Inner { version, macos, chip, memory_gb, jobs, hosts, connections, paths, .. } = &*self.0;
        let job = self.job_view().or_else(|| {
            let id = jobs.past().into_iter().next()?.id;
            Some(self.view_of(id.clone(), jobs.job(&id)?))
        });
        let people = connections.connections();
        let mut called: Vec<_> = people.iter().map(|c| c.card.name.clone()).collect();
        called.extend(connections.waiting().into_iter().map(|w| w.name));
        called.extend(jobs.past().into_iter().map(|job| job.host_name));
        called
            .extend(job.iter().flat_map(|job| job.team.iter().flat_map(|team| &team.macs)).map(|mac| mac.name.clone()));
        let names = Names::new(&paths.home, &connections.name(), called);
        let app = self.app_view();
        let setup = app.setup.and_then(|setup| setup.problem);
        let setup_failed = setup.is_some();
        let trouble = [app.broken, setup, app.scripts.problem, self.network_view().problem];
        let mut lines = vec![
            format!("PostLab {version}, macOS {macos}, {chip}, {memory_gb:.0} GB"),
            format!("Sharing: {}", self.0.sharing.snapshot().status.title()),
            format!(
                "Connections: {}, {} online",
                people.len(),
                hosts.all().iter().filter(|h| self.is_online(h)).count()
            ),
        ];
        lines.extend(trouble.into_iter().flatten().map(|why| format!("Problem: {why}")));
        let mut parts = vec![ReportPart { title: "This Mac".into(), lines }];
        parts.extend(job.map(|job| ReportPart { title: "The run".into(), lines: about_run(&job) }));
        for (title, module) in [
            ("App", "postlab.app"),
            ("Scripts", "postlab.gateway"),
            ("Lending", "postlab.engine"),
            ("Network", "postlab.link"),
        ] {
            parts.push(ReportPart {
                title: format!("{title}, the end of its log"),
                lines: report::end_of_log(&paths.logs, module),
            });
        }
        if setup_failed {
            let log = report::end_of(&paths.setup_log());
            parts.push(ReportPart {
                title: "Setup, the end of its log".into(),
                lines: log.lines().map(Into::into).collect(),
            });
        }
        report::write(&parts, &names)
    }

    /// Some of the answers that a run learned from at one step, or the newest.
    pub fn answers(&self, id: &str, step: Option<u32>) -> AnswersView {
        run_page::answers(&self.0.jobs.folder(id).unwrap_or_default(), step)
    }

    // Connections

    /// The link to send, whole: the newest that still works, or a new one.
    pub fn invite(&self) -> Result<String, String> {
        self.0.connections.invite().map(|link| self.whole_link(&link)).map_err(|e| e.words())
    }

    /// One for so many days and Macs. None: without an end, and for as many as press it.
    pub fn new_link(&self, days: Option<u32>, places: Option<u32>) -> Result<String, String> {
        self.0.connections.new_link(days, places).map(|link| self.whole_link(&link)).map_err(|e| e.words())
    }

    fn whole_link(&self, link: &str) -> String {
        format!("{}#{link}", self.0.link_page)
    }

    pub fn cancel_invitation(&self, id: &str) -> Result<(), String> {
        self.0.connections.cancel_invitation(id).map_err(|e| e.words())
    }

    /// A link that was pressed. Asks whether to connect with whoever made it, or shows what's wrong
    /// with it.
    pub fn open_link(&self, text: &str) {
        self.0.settings.update(|s| s.looked_for_invitation = true); // here it is
        let asking = match self.0.connections.read_link(text) {
            Ok(Opened { name, .. }) => Asking { name, link: Ok(text.into()) },
            Err(e) => Asking { name: String::new(), link: Err(e.words()) },
        };
        self.change(|ui| ui.asking = Some(asking));
    }

    /// What to open in the browser, once ever: if somebody came here by an invitation, the page
    /// behind it has kept it, and opens it in PostLab.
    pub fn first_page(&self) -> Option<String> {
        let mut looked = true;
        self.0.settings.update(|s| looked = std::mem::replace(&mut s.looked_for_invitation, true));
        (!looked).then(|| format!("{}#first-start", self.0.link_page))
    }

    pub fn close_link(&self) {
        self.change(|ui| ui.asking = None);
    }

    /// Yes, with whoever that link is from.
    pub fn connect(&self) -> Result<(), String> {
        let asking = self.ui().asking.as_ref().and_then(|asking| asking.link.clone().ok());
        let Some(link) = asking else { return Ok(()) };
        self.0.connections.connect(&link).map_err(|e| e.words())?;
        self.close_link();
        self.show_page(Page::Network);
        Ok(())
    }

    pub fn stop_waiting(&self, person: &str) -> Result<(), String> {
        self.about(person, Connections::stop_waiting)
    }

    pub fn disconnect(&self, person: &str) -> Result<(), String> {
        self.about(person, Connections::disconnect)
    }

    fn about(
        &self,
        person: &str,
        change: fn(&Connections, &Id) -> Result<(), connections::Problem>,
    ) -> Result<(), String> {
        let person = person.parse().map_err(|_| "PostLab doesn't know that person.")?;
        change(&self.0.connections, &person).map_err(|e| e.words())
    }

    fn name_of(&self, person: &str) -> Option<String> {
        let connections = self.0.connections.connections();
        connections.into_iter().find(|c| c.card.person.to_string() == person).map(|c| c.card.name)
    }

    // Which Mac

    /// All that there are, for the gateway: how to reach each, and what it said about itself.
    /// `new`: more may be heard from in a moment.
    fn macs(&self, new: bool) -> Value {
        let Inner { hosts, jobs, sharing, version, own_mac_for, .. } = &*self.0;
        let this_mac = sharing.snapshot().endpoint_id;
        let mac = |host: SavedHost| {
            let way = hosts.connection(&host.id);
            json!({
                "id": host.endpoint_id, "name": host.display_name(),
                "url": way.as_ref().map(HostConnection::base_url), "key": way.map_or(String::new(), |way| way.key),
                "says": hosts.status(&host.id).as_ref().and_then(HostStatus::info),
                "this_mac": this_mac.as_ref() == Some(&host.endpoint_id),
                "holds_ours": jobs.unfinished_job(&host.endpoint_id).is_some(),
            })
        };
        let macs: Vec<Value> = hosts.all().into_iter().map(mac).collect();
        let own = sharing.for_own_runs().map(|(way, free)| {
            let room_gb = sharing.memory_cap_gb();
            json!({"id": way.endpoint_id, "url": way.base_url(), "key": way.key, "free": free, "room_gb": room_gb})
        });
        json!({"version": version, "new": new, "macs": macs, "own": own, "own_for": *own_mac_for.locked()})
    }

    fn candidates(&self) -> Vec<Candidate> {
        let candidate = |host: SavedHost| Candidate {
            status: self.0.hosts.status(&host.id).unwrap_or(HostStatus::Offline),
            holds_ours: self.0.jobs.unfinished_job(&host.endpoint_id).is_some(),
            host,
        };
        self.0.hosts.all().into_iter().map(candidate).collect()
    }

    fn with_need<T>(&self, base_model: &str, then: impl FnOnce(&Need) -> T) -> T {
        let own = self.0.sharing.snapshot().endpoint_id;
        let version = &self.0.version;
        then(&Need { base_model, version, own_endpoint: own.as_deref(), taken: &[], not_on: &[], tokens: None })
    }

    /// The best of those that haven't refused yet.
    fn next_mac(&self, search: &mut Search, run: &NeedMac) -> Result<(HostConnection, String), String> {
        let NeedMac { base_model, taken, not_on, tokens, .. } = run;
        let mut left = self.candidates();
        left.retain(|c| search.refused.iter().all(|(id, _)| *id != c.host.id));
        loop {
            let best = self.with_need(base_model, |need| {
                pick::best(&left, &Need { taken, not_on, tokens: *tokens, ..*need }, &self.0.speeds)
                    .map(|c| c.host.clone())
            });
            let Some(host) = best else { break };
            if let Some(connection) = self.0.hosts.connection(&host.id) {
                let name = host.display_name();
                search.now = Some(host);
                return Ok((connection, name));
            }
            left.retain(|c| c.host.id != host.id); // its link has just gone
        }
        let others = self.with_need(base_model, |need| why_not(&left, &Need { taken, not_on, ..*need }));
        let all: Vec<_> = search.refused.iter().map(|(_, note)| note.clone()).chain(others).collect();
        Err(match all.as_slice() {
            [] => "No other Mac is online.".into(),
            all => format!("No Mac could take this job. {}.", all.join(". ")),
        })
    }

    // Scripts

    /// Tries again for a while if a Mac may still say that it's free: PostLab has only just started,
    /// or our last run there has only just ended.
    fn heard<T>(&self, mut find: impl FnMut() -> Result<T, String>) -> Result<T, String> {
        let start = Instant::now();
        let ours = |c: &Candidate| !c.holds_ours && c.status.info().is_some_and(|mac| mac.busy && mac.yours);
        loop {
            let found = find();
            let wait = if self.0.links.is_new() {
                CONNECT_WITHIN
            } else if self.candidates().iter().any(ours) {
                FREE_WITHIN
            } else {
                Duration::ZERO
            };
            if found.is_ok() || start.elapsed() >= wait {
                return found;
            }
            thread::sleep(Duration::from_millis(50));
        }
    }

    /// With what a planner has to know of it.
    fn found(&self, host: HostConnection, name: String, base_model: &str) -> Found {
        let candidates = self.candidates();
        let mac = candidates.iter().find(|c| c.host.endpoint_id == host.endpoint_id);
        let info = mac.and_then(|mac| mac.status.info());
        let facts = Facts {
            room_gb: info.map(HostInfo::room),
            speed: self.0.speeds.of(&host.endpoint_id, base_model),
            link: self.0.speeds.link(&host.endpoint_id),
            join_s: mac.map(|mac| mac.join_s(base_model)),
            stays: info.map(|info| info.stays),
            helped: info.map(|info| info.helped_h),
        };
        Found { host, name, facts }
    }

    /// An idle Mac that can help with that run, the fastest first.
    fn helper(&self, need: &NeedHelper) -> Option<Found> {
        let mut left = self.candidates();
        loop {
            let best = self.with_need(&need.base_model, |all| {
                let idle = Need { not_on: &need.not_on, tokens: need.tokens, ..*all };
                pick::to_help(&left, &idle, &self.0.speeds, need.part).map(|c| c.host.clone())
            })?;
            if let Some(host) = self.0.hosts.connection(&best.id) {
                return Some(self.found(host, best.display_name(), &need.base_model));
            }
            left.retain(|c| c.host.id != best.id); // its link has just gone
        }
    }

    /// The biggest model that each Mac online now takes, even if it's busy.
    fn rooms_gb(&self) -> Vec<f64> {
        self.with_need("", |need| {
            let others = self.candidates().into_iter().filter(|c| c.cant(need) != Some(Cant::ThisMac));
            others.filter_map(|c| Some(c.status.info()?.max_model_gb)).collect()
        })
    }

    /// A Mac that could take it is only busy, or on battery for now.
    fn may_get_free(&self, run: &NeedMac) -> bool {
        self.with_need(&run.base_model, |need| {
            let need = Need { taken: &run.taken, not_on: &run.not_on, ..*need };
            self.candidates().iter().any(|c| c.cant(&need).is_none_or(Cant::passes))
        })
    }

    /// Macs that could hold some layers of a model that fits none of them now. A model that would fit a
    /// busy one waits for it. But one whose owner's apps need the memory may never have it free.
    fn together(&self, run: &NeedMac) -> Vec<CouldShare> {
        self.with_need(&run.base_model, |need| {
            let need = Need { taken: &run.taken, not_on: &run.not_on, ..*need };
            let candidates = self.candidates();
            let soon = |cant: Cant| cant.passes() && cant != Cant::TooFull;
            if candidates.iter().any(|c| c.cant(&need).is_none_or(soon)) {
                return Vec::new();
            }
            let part = |c: &Candidate| {
                let cant = c.cant_take_part(&need);
                let host = self.0.hosts.connection(&c.host.id)?;
                let mac = self.found(host, c.host.display_name(), &run.base_model);
                cant.is_none_or(Cant::passes).then_some(CouldShare { mac, free: cant.is_none() })
            };
            candidates.iter().filter_map(part).collect()
        })
    }

    /// This Mac's room for some layers of the user's own run, and whether they said yes.
    fn own_share(&self, run: &str) -> Option<(CouldShare, bool)> {
        let (host, free) = self.0.sharing.for_own_runs()?;
        let facts = Facts { room_gb: Some(self.0.sharing.memory_cap_gb()), ..Facts::default() };
        let mac = Found { host, name: "This Mac".into(), facts };
        let allowed = self.0.own_mac_for.locked().contains(run);
        Some((CouldShare { mac, free }, allowed))
    }

    /// The run asked for this Mac too. It asks again by itself in a moment.
    pub fn use_this_mac(&self, run: &str) {
        self.0.own_mac_for.locked().insert(run.into());
        (self.0.changed)();
    }

    fn is_online(&self, host: &SavedHost) -> bool {
        matches!(self.0.hosts.status(&host.id), Some(HostStatus::Online(_)))
    }

    /// The Mac that has a run's saved states, whatever it's doing: it says itself if it's busy.
    fn this_mac(&self, endpoint_id: &str) -> Result<Found, String> {
        self.heard(|| {
            let host = self.0.hosts.with_endpoint_id(endpoint_id);
            let host = host.ok_or("The Mac that has this saved state isn't in PostLab any more.")?;
            let name = host.display_name();
            let connection = self.0.hosts.connection(&host.id).filter(|_| self.is_online(&host));
            let connection = connection.ok_or(format!("This saved state is on {name}, which is offline."))?;
            Ok(Found { host: connection, name, facts: Facts::default() })
        })
    }

    /// Scripts with the old key are refused from now on.
    pub fn new_script_key(&self) -> Result<(), String> {
        self.0.gateway.new_key().map_err(|e| format!("Couldn't keep the new key: {e}"))
    }

    /// How fast its Macs are, for choosing the next time.
    fn measure(&self, id: &str, event: &ProgressEvent) {
        let speeds = &self.0.speeds;
        let Some(meta) = self.0.jobs.meta(id) else { return };
        let step = match event {
            ProgressEvent::Step(step) => step,
            ProgressEvent::Trained(trained) => {
                for mac in &trained.macs {
                    let Some(id) = &mac.id else { continue };
                    if let (Some(tokens), Some(seconds)) = (trained.tokens, mac.seconds) {
                        speeds.saw(id, &meta.base_model, tokens as f64 * mac.share, seconds);
                    }
                    speeds.saw_link(id, mac.bytes_per_s.unwrap_or(0.0));
                }
                return;
            }
            _ => return speeds.keep(),
        };
        if self.0.jobs.job(id).is_some_and(|job| run_page::team(&job).is_some()) {
            return; // the step was several Macs' work
        }
        if let (Some(mac), Some(seconds)) = (&meta.host_id, step.mac_s) {
            speeds.saw(mac, &meta.base_model, step.tokens as f64, seconds);
        }
    }

    // Jobs

    pub fn cancel_job(&self, id: &str) {
        self.0.jobs.stopping(id);
        self.0.gateway.stop_run(id);
    }

    pub fn delete_job(&self, id: &str) -> Result<(), String> {
        self.0.jobs.delete(id).map_err(|e| format!("Couldn't delete the job: {e}"))
    }

    /// For showing it in the Finder: its adapter, or its folder before there is one.
    pub fn job_folder(&self, id: &str) -> Option<PathBuf> {
        let folder = self.0.jobs.folder(id).filter(|folder| folder.is_dir())?;
        Some(Some(folder.join("adapter")).filter(|adapter| adapter.is_dir()).unwrap_or(folder))
    }

    pub fn save_adapter(&self, id: &str, target: &Path) -> Result<(), String> {
        self.0.jobs.save_adapter(id, target).map_err(|e| format!("Couldn't save the adapter: {e}"))
    }

    /// Needs the job's session and a way to its host.
    fn target(&self, id: &str) -> Option<TryItTarget> {
        let done = self.0.jobs.job(id)?.done?;
        let meta = self.0.jobs.meta(id)?;
        let host = self.0.hosts.with_endpoint_id(meta.host_id.as_deref()?)?;
        Some(TryItTarget {
            host: self.0.hosts.connection(&host.id)?,
            base_model: meta.base_model,
            session_id: done.session_id?,
            sampler_path: done.sampler_path.unwrap_or_default(),
        })
    }

    /// Deletes the job's data on the host, which is then free. How it went shows on the job.
    pub fn finish_job(&self, id: &str) {
        let id = id.to_string();
        let busy = self.change(|ui| {
            let busy = ui.finishing.is_some();
            if !busy {
                Self::close_chat_of(ui);
                (ui.finishing, ui.finish_problem) = (Some(id.clone()), None);
            }
            busy
        });
        if busy {
            return;
        }
        let app = self.clone();
        thread::spawn(move || {
            let problem = match app.target(&id).map(|target| app.0.jobs.finish(&id, &target)) {
                Some(Finished::Deleted | Finished::AlreadyGone) => None,
                Some(Finished::Failed(why)) => Some(format!("Couldn't finish: {why}")),
                None => Some("Couldn't finish: the host can't be reached right now. See Network for why.".into()),
            };
            app.change(|ui| {
                ui.finishing = None;
                ui.finish_problem = problem.map(|why| (id, why));
            });
        });
    }

    // Try it

    pub fn open_chat(&self, id: &str) -> Result<(), String> {
        let target = self.target(id).ok_or("The host can't be reached right now. See Network for why.")?;
        if target.sampler_path.is_empty() {
            return Err("Your script saved no weights to try. Call save_weights_for_sampler with a name.".into());
        }
        let chat = self.0.jobs.try_it(target, self.0.changed.clone());
        chat.start().map_err(|e| format!("Couldn't start the chat: {e}"))?;
        self.change(|ui| {
            Self::close_chat_of(ui);
            ui.chat = Some((id.into(), chat));
        });
        Ok(())
    }

    /// Nothing is sent for blank text or when the helper isn't running (the page says so).
    pub fn ask_both(&self, text: &str) {
        let chat = self.ui().chat.as_ref().map(|(_, chat)| chat.clone());
        if let Some(chat) = chat {
            chat.send(text);
        }
    }

    pub fn close_chat(&self) {
        self.change(Self::close_chat_of);
    }

    fn close_chat_of(ui: &mut Ui) {
        if let Some((_, chat)) = ui.chat.take() {
            chat.stop();
        }
    }

    // Sharing

    /// Turning it off during a friend's job asks first, unless `sure`. False if it asks.
    pub fn set_sharing(&self, on: bool, sure: bool) -> bool {
        if on && !self.is_ready() {
            return true;
        }
        if !on && !sure && self.0.sharing.snapshot().run().is_some() {
            self.ask(Ask::StopSharing);
            return false;
        }
        self.stop_asking();
        self.0.settings.update(|s| s.sharing = on);
        self.0.sharing.set_on(on);
        true
    }

    pub fn is_sharing(&self) -> bool {
        self.0.sharing.snapshot().on
    }

    pub fn stop_friends_job(&self) {
        self.stop_asking();
        let sharing = self.0.sharing.clone();
        thread::spawn(move || sharing.stop_job());
    }

    pub fn dismiss_lid_notice(&self) {
        self.0.sharing.dismiss_lid_notice();
    }

    pub fn set_limits(&self, memory_cap_percent: u32, only_on_power: bool) {
        self.0.settings.update(|s| {
            s.set_memory_cap_percent(memory_cap_percent);
            s.only_on_power = only_on_power;
        });
        self.0.sharing.apply_settings();
    }

    // What the page is sent

    /// All of it, for a page that has just loaded.
    pub fn parts(&self) -> Vec<Part> {
        vec![
            Part::App(self.app_view()),
            Part::Network(self.network_view()),
            Part::Hosts(self.0.hosts.all().iter().map(|host| self.host_view(host)).collect()),
            Part::Jobs(self.job_rows()),
            Part::Job(self.job_view().map(Box::new)),
            Part::Chat(self.chat_view()),
            Part::Share(self.share_view()),
        ]
    }

    /// The menu bar item, the same whatever page is open.
    fn menu_view(&self) -> MenuView {
        let (sharing, ready) = (self.0.sharing.snapshot(), self.is_ready());
        let title = sharing.status.title();
        MenuView {
            state: match &sharing.job {
                _ if !ready => "Finish setup in PostLab".into(),
                Some(job) if !job.trained && !job.helping => format!("{title}: step {}", job.step),
                _ => title.into(),
            },
            own_job: self.0.jobs.current().map(|job| match self.0.jobs.running_count() {
                0 | 1 => format!("Your fine-tune: {}", job.progress_text().to_lowercase()),
                n => format!("Your fine-tunes: {n} going"),
            }),
            can_share: ready,
            sharing: sharing.on,
            friends_job: sharing.run().is_some(),
            network: self.network_news(),
            icon: sharing.status.icon(),
        }
    }

    fn network_news(&self) -> Vec<News> {
        let people = self.0.connections.connections().into_iter().map(|c| News {
            id: c.card.person.to_string(),
            title: format!("{} is connected", c.card.name),
            text: "You can use each other's Macs while they're idle.",
        });
        people.collect()
    }

    fn app_view(&self) -> AppView {
        let settings = self.0.settings.get();
        let update = self.ui().update.clone();
        let waits_for = self.in_the_way();
        AppView {
            screen: self.screen(),
            page: settings.page,
            version: self.0.version.clone(),
            job_running: self.0.jobs.current().is_some(),
            share_badge: self.0.sharing.snapshot().status.badge(),
            setup: self.0.setup.as_ref().map(setup_view),
            broken: self.0.broken.clone(),
            ask: self.ui().ask,
            scripts: ScriptsView {
                url: gateway::url(),
                ready: self.0.gateway.is_ready(),
                problem: self.0.gateway.problem(),
                install: format!("pip install '{}[training]'", self.0.package.display()),
            },
            updating: update == Update::Installing,
            update: match update {
                Update::Ready { version, problem } => Some(UpdateView {
                    version,
                    text: problem.unwrap_or_else(|| waits_for.unwrap_or(InTheWay::Window).words().into()),
                    can: waits_for.is_none_or(InTheWay::can_be_overruled),
                }),
                _ => None,
            },
        }
    }

    fn network_view(&self) -> NetworkView {
        let Inner { connections, hosts, jobs, links, .. } = &*self.0;
        let running: Vec<_> = jobs.running().iter().filter_map(|job| jobs.meta(&job.id)).collect();
        let person = |connections::Connection { card, .. }: &connections::Connection| {
            let mac = card.mac.lends.to_string();
            PersonView {
                person: card.person.to_string(),
                name: card.name.clone(),
                mac: hosts.with_endpoint_id(&mac).map(|host| host.id),
                your_run: running
                    .iter()
                    .find(|run| run.host_id.as_ref() == Some(&mac))
                    .map(|run| run.name.clone().unwrap_or_else(|| model_name(&run.base_model).into())),
            }
        };
        let waiting = |w: connections::Waiting| WaitingView {
            person: w.person.to_string(),
            problem: w.failed.map(|why| {
                let what = if why == Taken::Used { "is full" } else { "has ended" };
                format!("This invitation {what}. Ask for a new one.")
            }),
            name: w.name,
        };
        let ms = |seconds: i64| seconds as f64 * 1000.0;
        let everyone = connections.connections();
        let invitation = |i: connections::Invitation| InvitationView {
            link: self.whole_link(&i.link),
            id: i.secret,
            made: ms(i.made),
            until: i.until.map(ms),
            places: i.places,
            used: i.joined.len() as u32,
            people: everyone
                .iter()
                .map(|c| c.card.person)
                .filter(|p| i.joined.contains(p))
                .map(|p| p.to_string())
                .collect(),
        };
        NetworkView {
            name: connections.name(),
            problem: links.problem(),
            invitations: connections.invitations().into_iter().map(invitation).collect(),
            people: everyone.iter().map(person).collect(),
            waiting: connections.waiting().into_iter().map(waiting).collect(),
            asking: self
                .ui()
                .asking
                .as_ref()
                .map(|asking| AskingView { name: asking.name.clone(), problem: asking.link.clone().err() }),
            idle: self.candidates().iter().filter(|c| c.status.can_take_jobs()).count() as u32,
        }
    }

    fn host_view(&self, host: &SavedHost) -> HostView {
        let status = self.0.hosts.status(&host.id).unwrap_or(HostStatus::Offline);
        let advice = match &status {
            HostStatus::Offline => self.0.links.problem(),
            HostStatus::Online(_) => None,
        };
        let held = status.is_busy().then(|| self.0.jobs.unfinished_job(&host.endpoint_id)).flatten();
        let held_by = held.map(|job| job.id);
        HostView {
            id: host.id.clone(),
            name: host.display_name(),
            mac: host.kind.clone().unwrap_or_default(),
            status: if held_by.is_some() { "Waiting for you to finish" } else { status.label() },
            tone: match &status {
                HostStatus::Online(_) if status.can_take_jobs() => Tone::Good,
                HostStatus::Online(info) if info.busy => Tone::Warn,
                _ => Tone::Plain, // it's theirs, so nothing is wrong when it can't be used
            },
            advice,
            can_take_jobs: status.can_take_jobs(),
            yours: status.info().is_some_and(|info| info.yours),
            seen: host.seen.filter(|_| status.info().is_none()).map(|seen| seen * 1000.0),
            specs: status.info().map(|info| HostSpecs {
                chip: info.chip.clone(),
                memory_gb: info.memory_gb,
                max_model_gb: info.max_model_gb,
                macos: info.macos.clone(),
                engine: format!("PostLab {}", info.version),
                on_battery: info.on_battery,
            }),
            path: status
                .info()
                .and_then(|_| self.0.hosts.path(&host.id))
                .map(|path| PathView { relay: path.kind == Some(PathKind::Relay), rtt_ms: path.rtt_ms }),
            endpoint_id: host.endpoint_id.clone(),
            held_by,
        }
    }

    fn job_rows(&self) -> Vec<JobRow> {
        let row = |job: crate::jobs::JobSummary| JobRow {
            model: model_name(&job.base_model).into(),
            dataset: dataset_name(&job.dataset_name),
            host: job.host_name,
            created_at: millis(job.created_at),
            status: match &job.waiting {
                Some(reason) if job.is_code => run_page::waiting(reason).0,
                _ if job.is_code && job.status == "Cancelled" => "Stopped by you",
                _ => job.status,
            },
            running: job.status == "Running",
            tone: match job.status {
                _ if job.waiting.is_some() => Tone::Warn,
                "Done" => Tone::Good,
                "Failed" => Tone::Bad,
                _ => Tone::Plain,
            },
            step: job.glance.step,
            loss: job.glance.loss,
            reward: job.glance.reward,
            curve: job.glance.curve,
            unfinished: job.data_on_host,
            is_code: job.is_code,
            name: job.name,
            id: job.id,
        };
        self.0.jobs.past().into_iter().map(row).collect()
    }

    fn job_view(&self) -> Option<JobView> {
        let jobs = &self.0.jobs;
        let live = jobs.running();
        let (id, job) = {
            let mut ui = self.ui();
            let id = ui.open_job.clone()?;
            if let Some(job) = live.into_iter().find(|job| job.id == id) {
                ui.replay = Some(job);
            } else if ui.replay.as_ref().is_some_and(|job| job.phase.is_running()) {
                ui.replay = jobs.job(&id); // it has just ended
            }
            (id, ui.replay.clone()?)
        };
        Some(self.view_of(id, job))
    }

    fn view_of(&self, id: String, mut job: Job) -> JobView {
        let Inner { jobs, hosts, .. } = &*self.0;
        let meta = jobs.meta(&id);
        let host_id = meta.as_ref().and_then(|meta| meta.host_id.clone());
        let host = host_id.as_deref().and_then(|endpoint_id| hosts.with_endpoint_id(endpoint_id));
        // As it's called now, or as it was when the job ran.
        let host_name = host
            .as_ref()
            .map(SavedHost::display_name)
            .or_else(|| meta.as_ref().map(|meta| meta.host_name.clone()))
            .unwrap_or_else(|| "the host".into());
        // The gateway only hears that once its connection breaks, half a minute later.
        let gone = host.as_ref().is_some_and(|host| !self.is_online(host));
        if gone && job.phase == Phase::Running && job.waiting.is_none() {
            job.waiting = Some("unavailable".into());
        }
        let settings = meta.as_ref();
        let is_code = settings.is_some_and(|meta| meta.is_code());
        let notes = if is_code { run_page::notes(&job, &host_name) } else { Vec::new() };
        let trend = job.trend();
        let (status, tone) = if is_code {
            run_page::status(&job, settings.is_some_and(|meta| meta.only_asks()))
        } else {
            // An older version's, long over.
            let tone = match job.phase {
                Phase::Done => Tone::Good,
                Phase::Failed { .. } => Tone::Bad,
                _ => Tone::Plain,
            };
            (job.phase.word(), tone)
        };
        JobView {
            model: meta.as_ref().map_or_else(|| "?".into(), |meta| model_name(&meta.base_model).into()),
            dataset: meta.as_ref().map_or_else(|| "?".into(), |meta| dataset_name(&meta.dataset_name)),
            created_at: meta.as_ref().map_or(0.0, |meta| millis(meta.created_at)),
            running: job.phase.is_running(),
            cancelling: job.cancelling,
            done: job.phase == Phase::Done,
            status,
            tone,
            progress: job.progress_text(),
            step: job.current_step(),
            total_steps: job.total_steps,
            examples: job.examples.map(|n| n as u32),
            points: thinned(job.points.iter().filter_map(|p| Some((p.step, p.loss?))).collect(), MOST_POINTS),
            held_out: thinned(job.held_out.clone(), MOST_POINTS),
            resumed_from: job.resumed_from,
            cut_at: job.points.last().map(|p| p.step).filter(|_| !job.phase.is_running() && job.phase != Phase::Done),
            numbers: run_page::numbers(&job),
            time: run_page::time(&job),
            writing: run_page::writing(&job),
            team: run_page::team(&job),
            asks_for_this_mac: job.phase.is_running() && job.waiting.as_deref() == Some("own_mac"),
            rewards: run_page::rewards(&job),
            learns_with: meta.as_ref().and_then(|meta| meta.learns_with().map(Into::into)),
            saved: run_page::saved(&job, jobs.folder(&id).as_deref()),
            moves: run_page::moves(&job),
            first_loss: job.points.iter().find_map(|p| p.loss),
            loss: job.points.iter().rev().find_map(|p| p.loss),
            trend: trend.words(),
            trend_tone: match trend {
                Trend::Learning => Tone::Good,
                Trend::GoingUp => Tone::Warn,
                Trend::Flat | Trend::TooEarly => Tone::Plain,
            },
            tokens_per_second: job.tokens_per_second(),
            seconds_left: job.eta().filter(|_| !job.cancelling),
            seconds: job.points.last().map(|p| p.elapsed),
            notes,
            failure: match &job.phase {
                Phase::Failed { code, .. } => {
                    Some(Failure { code: code.clone(), text: job.failure_text().unwrap_or_default() })
                }
                _ => None,
            },
            settings: JobSettings {
                steps: settings.map(|m| m.steps).filter(|steps| *steps > 0),
                batch_size: settings.and_then(|m| m.batch_size),
                learning_rate: settings.and_then(|m| m.learning_rate),
                rank: settings.and_then(|m| m.rank),
            },
            session_id: job.done.as_ref().and_then(|done| done.session_id.clone()),
            has_adapter: job.adapter_dir.is_some(),
            is_code,
            name: meta.as_ref().and_then(|meta| meta.name.clone()),
            seed: meta.as_ref().and_then(|meta| meta.more.get("seed")?.as_f64()),
            download: job.download_text(),
            result: self.held_view(&id, &job, meta.as_ref(), host.as_ref(), &host_name),
            host_id: host.map(|host| host.id),
            host_name,
            checkpoints: job.checkpoints,
            answers: job.compares,
            id,
        }
    }

    /// A done job's data on its host, and what can be done about it.
    fn held_view(
        &self,
        id: &str,
        job: &Job,
        meta: Option<&crate::jobs::JobMeta>,
        host: Option<&SavedHost>,
        name: &str,
    ) -> Option<HeldView> {
        job.done.as_ref().filter(|_| job.phase == Phase::Done)?.session_id.as_ref()?;
        let ui = self.ui();
        let finished = meta.is_some_and(|meta| meta.finished_at.is_some());
        let expired = meta.is_some_and(|meta| meta.created_at <= OffsetDateTime::now_utc() - HOST_KEEPS_FOR);
        let reachable = !finished && !expired && host.is_some_and(|host| self.is_online(host));
        let text = if finished {
            format!("{name} is free, and this job's data on it is deleted. The adapter on this Mac stays.")
        } else if expired {
            format!("{name} deletes a job's data after 24 hours. The adapter on this Mac stays.")
        } else if host.is_none() {
            format!("{name} can't be used any more: you're not connected with its owner.")
        } else if !reachable {
            format!("Connecting to {name}…")
        } else if meta.is_some_and(|meta| meta.is_code()) {
            format!("{name} is free again. It keeps what this run saved for 24 hours, or until you finish.")
        } else {
            format!(
                "{name} keeps this job's data, and takes no other job, until you finish. \
                 By itself it's free after 30 idle minutes, and the data is deleted after 24 hours."
            )
        };
        Some(HeldView {
            text,
            reachable,
            can_try: reachable && job.done.as_ref().is_some_and(|done| done.sampler_path.is_some()),
            finished: finished || expired,
            finishing: ui.finishing.as_deref() == Some(id),
            problem: ui.finish_problem.as_ref().filter(|(job, _)| job == id).map(|(_, why)| why.clone()),
        })
    }

    fn chat_view(&self) -> Option<ChatView> {
        let (job_id, chat) = self.ui().chat.clone()?;
        let conversation = chat.conversation();
        Some(ChatView {
            job_id,
            exchanges: conversation.exchanges,
            running: conversation.running,
            problem: conversation.problem,
        })
    }

    fn share_view(&self) -> ShareView {
        let settings = self.0.settings.get();
        let now = self.0.sharing.snapshot();
        let owner = now.job.as_ref().and_then(|job| self.name_of(job.owner.as_deref()?));
        ShareView {
            title: now.status.title(),
            detail: match (&now.status, &owner) {
                (Status::Helping, Some(name)) => {
                    format!("It helps with a run from {name} on another Mac. Any job can still have this Mac at once.")
                }
                (Status::Training, Some(name)) => {
                    format!("A run from {name} is on this Mac, which stays awake until it ends.")
                }
                (status, _) => status.detail().into(),
            },
            tone: match now.status {
                Status::Off | Status::Starting | Status::WhileAway => Tone::Plain,
                Status::Available | Status::Training | Status::Helping | Status::Trained => Tone::Good,
                Status::Paused | Status::LowBattery | Status::NoInternet => Tone::Warn,
                Status::Error(_) => Tone::Bad,
            },
            on: now.on,
            job: now.job.filter(|job| !job.helping).map(|job| FriendsJobView {
                owner,
                model: model_name(&job.base_model).into(),
                session_id: job.session_id,
                started_at: job.started_at * 1000.0,
                last_activity: job.last_activity * 1000.0,
                trained: job.trained,
                step: job.step,
                loss: job.loss,
                memory_gb: job.memory_gb,
            }),
            // The title says it already, unless a job is running.
            reach: now.reach.filter(|_| now.status != Status::NoInternet).map(|reach| match reach {
                Reach::Reachable => ReachView { text: "Reachable from anywhere", tone: Tone::Good },
                Reach::Connecting => ReachView { text: "Connecting…", tone: Tone::Plain },
                Reach::Offline => {
                    ReachView { text: "No internet connection: nobody can reach this Mac", tone: Tone::Warn }
                }
            }),
            endpoint_id: now.endpoint_id,
            relay: now.relay,
            lid_notice: now.lid_notice,
            notice: now.notice,
            settings_pending: now.settings_pending,
            memory_cap_percent: settings.memory_cap_percent(),
            memory_cap_gb: self.0.sharing.memory_cap_gb(),
            only_on_power: settings.only_on_power,
            chip: self.0.chip.clone(),
            memory_gb: self.0.memory_gb,
            on_battery: now.power == PowerState::Battery,
            battery_percent: now.battery_percent,
            open_at_login: self.0.login.as_ref().map(LoginItem::is_on),
        }
    }
}

/// One job's way from Mac to Mac.
#[derive(Default)]
struct Search {
    now: Option<SavedHost>,
    /// Each Mac's ID, and what it said.
    refused: Vec<(String, String)>,
}

impl Search {
    /// The Mac it's at said no. Returns that in words.
    fn refused(&mut self, code: &str) -> String {
        let why = Cant::refusal(code).unwrap_or(Cant::Offline).words();
        let Some(host) = self.now.take() else { return why.into() };
        let note = format!("{}: {why}", host.display_name());
        self.refused.push((host.id, note.clone()));
        note
    }
}

/// What the gateway asks of the app. Weak, so that it doesn't keep it.
struct ForScripts {
    app: Weak<Inner>,
    /// By run.
    searches: Mutex<HashMap<String, Search>>,
}

impl ForScripts {
    fn app(&self) -> Option<App> {
        self.app.upgrade().map(App)
    }
}

impl ForScripts {
    fn find(&self, need: &NeedMac) -> Result<Found, String> {
        let app = self.app().ok_or("PostLab was quit.")?;
        if let Some(endpoint_id) = &need.only {
            return app.this_mac(endpoint_id);
        }
        let mut search = self.searches.locked().remove(&need.id).unwrap_or_default();
        if let Some(code) = &need.refused {
            search.refused(code);
        }
        let (host, name) = app.heard(|| app.next_mac(&mut search, need))?;
        self.searches.locked().insert(need.id.clone(), search);
        Ok(app.found(host, name, &need.base_model))
    }
}

impl Desk for ForScripts {
    fn find_mac(&self, need: &NeedMac) -> Result<Found, NotFound> {
        self.find(need).map_err(|why| {
            let app = self.app();
            let wait = need.only.is_none() && app.as_ref().is_some_and(|app| app.may_get_free(need));
            let together = app.as_ref().filter(|_| need.only.is_none()).map(|app| app.together(need));
            let own = app.as_ref().filter(|_| together.as_ref().is_some_and(|macs| !macs.is_empty()));
            let own = own.and_then(|app| app.own_share(&need.id));
            NotFound {
                why,
                room_gb: app.map_or(0.0, |app| app.rooms_gb().into_iter().fold(0.0, f64::max)),
                wait,
                together: together.unwrap_or_default(),
                own,
            }
        })
    }

    fn find_helper(&self, need: &NeedHelper) -> Option<Found> {
        self.app()?.helper(need)
    }

    fn rooms_gb(&self) -> Vec<f64> {
        let Some(app) = self.app() else { return Vec::new() };
        app.heard(|| Some(app.rooms_gb()).filter(|rooms| !rooms.is_empty()).ok_or_else(String::new)).unwrap_or_default()
    }

    fn run(&self, id: &str) {
        if let Some(app) = self.app()
            && app.0.jobs.run_changed(id)
        {
            app.open_job(Some(id.into()));
        }
    }

    fn progress(&self, id: &str, event: ProgressEvent) {
        if let Some(app) = self.app() {
            app.measure(id, &event);
            app.0.jobs.run_event(id, event);
        }
        // It has its Mac, or never will.
        self.searches.locked().remove(id);
    }

    fn gone(&self) {
        self.searches.locked().clear();
        if let Some(app) = self.app() {
            app.0.jobs.runs_gone();
        }
    }
}

/// For each that can't take the job.
fn why_not(candidates: &[Candidate], need: &Need) -> Vec<String> {
    candidates.iter().filter_map(|c| Some(c.why_not(c.cant(need).filter(|cant| *cant != Cant::ThisMac)?))).collect()
}

fn setup_view(setup: &Setup) -> SetupView {
    let (step, problem, shown) = match setup.phase() {
        setup::Phase::Running { step } => (step, None, 6),
        setup::Phase::Failed { step, message } => (step, Some(message), setup::KEPT_LINES),
        setup::Phase::Idle | setup::Phase::Ready => (0, None, 0),
    };
    let lines = setup.recent_lines();
    SetupView {
        titles: setup.titles(),
        step: step as u32,
        problem,
        lines: lines[lines.len().saturating_sub(shown)..].into(),
        log: setup.log().display().to_string(),
    }
}

fn millis(date: OffsetDateTime) -> f64 {
    date.unix_timestamp() as f64 * 1000.0
}

/// The bundled examples by their name on the page.
/// Everybody connected hears a new name of this Mac's. Not here: the Keychain may ask first.
fn follow_name(connections: &Arc<Connections>, device: &DeviceName) {
    let name = fitting_name(&device().unwrap_or_default());
    if connections.name() == name {
        return;
    }
    let connections = connections.clone();
    thread::spawn(move || {
        if let Err(e) = connections.set_name(&name) {
            applog::note(&format!("nobody could be told this Mac's new name: {}", e.words()));
        }
    });
}

fn dataset_name(file: &str) -> String {
    if file == "pirate_toy.jsonl" { "Pirate sample".into() } else { file.into() }
}

fn about_run(job: &JobView) -> Vec<String> {
    let mut lines = vec![format!("{}, {}: {}, {}", job.id, job.model, job.status, job.progress)];
    lines.extend(job.failure.iter().map(|why| format!("It stopped: {} ({})", why.text, why.code)));
    lines.extend(job.team.iter().map(|team| format!("On {} Macs: {}", team.macs.len(), team.text)));
    lines.extend(job.moves.iter().map(|moved| format!("Step {}: {}", moved.step, moved.text)));
    lines.extend(job.notes.iter().cloned());
    lines
}
