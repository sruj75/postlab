//! Looks for a new version, brings it here, and puts it in place when nothing is in the way
//! (SPEC-auto-update; the rules are in the core's `update.rs`). It needs neither Python nor the page.

use std::path::PathBuf;
use std::sync::mpsc::{self, Receiver, RecvTimeoutError, Sender, TryRecvError};
use std::sync::{Arc, Mutex, PoisonError};
use std::thread;
use std::time::{Duration, Instant};

use postlab_core::app::App;
use postlab_core::applog::note;
use postlab_core::login::BACKGROUND;
use postlab_core::platform;
use postlab_core::update::{InTheWay, Update};
use tauri::{AppHandle, Manager};
use tauri_plugin_updater::UpdaterExt;

const LOOK_EVERY: Duration = Duration::from_secs(60 * 60);
/// Opening PostLab waits this long for an answer, and then for the download.
const FIRST_ANSWER: Duration = Duration::from_secs(3);
const FIRST_DOWNLOAD: Duration = Duration::from_secs(30);
/// How often it's checked whether everything is out of the way.
const TICK: Duration = Duration::from_secs(5);

/// A new version that's here, its signature not yet checked: `install` does that.
struct Package {
    update: tauri_plugin_updater::Update,
    bytes: Vec<u8>,
}

#[derive(Clone)]
pub struct Updates(Arc<Inner>);

struct Inner {
    active: bool,
    /// The app's folder, `PostLab.app`.
    bundle: Option<PathBuf>,
    package: Mutex<Option<Package>>,
    now: Sender<()>,
    pressed: Mutex<Option<Receiver<()>>>,
}

impl Updates {
    /// Active only in a build that was given a place to look (`scripts/build-app.sh`).
    pub fn new(app: &AppHandle) -> Self {
        let config = app.config().plugins.0.get("updater").and_then(|updater| updater.get("endpoints")?.as_array());
        let program = std::env::current_exe().ok();
        let bundle =
            program.and_then(|p| p.ancestors().find(|dir| dir.extension() == Some("app".as_ref())).map(Into::into));
        let (now, pressed) = mpsc::channel();
        Self(Arc::new(Inner {
            active: config.is_some_and(|endpoints| !endpoints.is_empty()) && bundle.is_some(),
            bundle,
            package: Mutex::default(),
            now,
            pressed: Mutex::new(Some(pressed)),
        }))
    }

    pub fn is_active(&self) -> bool {
        self.0.active
    }

    pub fn start(&self, app: &AppHandle) {
        let pressed = self.0.pressed.lock().unwrap_or_else(PoisonError::into_inner).take();
        if let Some(pressed) = pressed.filter(|_| self.0.active) {
            let (updates, app) = (self.clone(), app.clone());
            thread::spawn(move || updates.run(&app, &pressed));
        }
    }

    /// **Update now** was pressed.
    pub fn now(&self) {
        let _ = self.0.now.send(());
    }

    /// PostLab is quitting, and everything it started is gone.
    pub fn install_on_the_way_out(&self) {
        if self.can_replace()
            && let Some(package) = self.take()
            && let Err(e) = package.update.install(&package.bytes)
        {
            note(&format!("couldn't install the update: {e}"));
        }
    }

    fn take(&self) -> Option<Package> {
        self.0.package.lock().unwrap_or_else(PoisonError::into_inner).take()
    }

    fn put(&self, package: Package) {
        *self.0.package.lock().unwrap_or_else(PoisonError::into_inner) = Some(package);
    }

    /// Without an administrator's password, which it never asks for by itself.
    fn can_replace(&self) -> bool {
        self.0.bundle.as_deref().is_some_and(platform::can_replace)
    }

    fn run(&self, app: &AppHandle, pressed: &Receiver<()>) {
        let core = app.state::<App>();
        let mut newest = None;
        let mut coming = None;
        if let Some(update) = look(app, FIRST_ANSWER) {
            newest = Some(update.version.clone());
            if self.can_replace() {
                core.show_update(Update::Installing);
            }
            let download = download(update);
            match download.recv_timeout(FIRST_DOWNLOAD) {
                Ok(package) => {
                    self.put(package);
                    let clear = core.in_the_way().is_none_or(InTheWay::can_be_overruled);
                    if clear && self.can_replace() && self.install(app) {
                        return;
                    }
                }
                Err(RecvTimeoutError::Timeout) => coming = Some(download),
                Err(RecvTimeoutError::Disconnected) => newest = None, // it failed; try again in an hour
            }
        }
        self.show(app);
        core.release();

        let mut next_look = Instant::now() + LOOK_EVERY;
        loop {
            let now = match pressed.recv_timeout(TICK) {
                Ok(()) => true,
                Err(RecvTimeoutError::Timeout) => false,
                Err(RecvTimeoutError::Disconnected) => return,
            };
            match coming.as_ref().map(Receiver::try_recv) {
                Some(Ok(package)) => {
                    coming = None;
                    self.put(package);
                    self.show(app);
                }
                Some(Err(TryRecvError::Disconnected)) => (coming, newest) = (None, None),
                Some(Err(TryRecvError::Empty)) | None => {}
            }
            let clear = match core.in_the_way() {
                None => now || self.can_replace(),
                Some(what) => now && what.can_be_overruled(),
            };
            if clear && self.has_package() && self.install(app) {
                return;
            }
            if Instant::now() >= next_look && coming.is_none() {
                next_look = Instant::now() + LOOK_EVERY;
                let found = look(app, FIRST_DOWNLOAD);
                // One that couldn't be installed is fetched again, an hour later.
                if let Some(update) = found.filter(|u| newest.as_ref() != Some(&u.version) || !self.has_package()) {
                    newest = Some(update.version.clone());
                    coming = Some(download(update));
                }
            }
        }
    }

    fn has_package(&self) -> bool {
        self.0.package.lock().unwrap_or_else(PoisonError::into_inner).is_some()
    }

    fn show(&self, app: &AppHandle) {
        let package = self.0.package.lock().unwrap_or_else(PoisonError::into_inner);
        let version = package.as_ref().map(|package| package.update.version.clone());
        drop(package);
        app.state::<App>().show_update(match version {
            Some(version) => Update::Ready { version, problem: None },
            None => Update::None,
        });
    }

    /// True when the new version is in place and this one is on its way out.
    fn install(&self, app: &AppHandle) -> bool {
        let core = app.state::<App>();
        let visible = core.is_visible();
        core.show_update(Update::Installing);
        if !core.stop_for_update() {
            self.show(app);
            core.release();
            return false; // a job has just come in
        }
        let Some(package) = self.take() else { return false };
        let version = package.update.version.clone();
        note(&format!("updating to {version}"));
        let args: &[&str] = if visible { &[] } else { &[BACKGROUND] };
        let bundle = self.0.bundle.clone().unwrap_or_default();
        let done = package.update.install(&package.bytes).map_err(|e| e.to_string());
        match done.and_then(|()| platform::reopen(&bundle, args).map_err(|e| e.to_string())) {
            Ok(()) => {
                app.exit(0);
                true
            }
            Err(e) => {
                note(&format!("couldn't install {version}: {e}"));
                let problem = Some(format!("It couldn't be installed ({e}). PostLab tries again within the hour."));
                core.show_update(Update::Ready { version, problem });
                core.release();
                false
            }
        }
    }
}

/// Nothing new, no internet and no answer in time are all the same here: carry on.
fn look(app: &AppHandle, timeout: Duration) -> Option<tauri_plugin_updater::Update> {
    let updater = app.updater_builder().timeout(timeout).build().ok()?;
    let found = tauri::async_runtime::block_on(async move { updater.check().await });
    found.inspect_err(|e| note(&format!("no answer about updates: {e}"))).ok()?
}

/// The channel closes without a package when it fails.
fn download(update: tauri_plugin_updater::Update) -> Receiver<Package> {
    let (done, package) = mpsc::channel();
    tauri::async_runtime::spawn(async move {
        match update.download(|_, _| {}, || {}).await {
            Ok(bytes) => drop(done.send(Package { update, bytes })),
            Err(e) => note(&format!("couldn't download the update: {e}")),
        }
    });
    package
}
