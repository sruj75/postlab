//! Four PostLabs on this Mac, with real engines, the real service and iroh: two share, two train.
//! Nobody pairs anything (SPEC-group: Success criteria). In `service/`: `npx wrangler dev --local`, then
//!
//!     POSTLAB_LIST_URL=http://127.0.0.1:8787 cargo test -p postlab-core --test group_real -- --ignored --nocapture
//!
//! The service must have an empty list. `POSTLAB_TEST_PYTHON` is another Python with PostLab in it.

mod common;

use std::path::{Path, PathBuf};
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::{Arc, Mutex};
use std::time::{Duration, Instant};

use common::*;
use postlab_core::app::{App, Config, DraftChange, SetupConfig};
use postlab_core::group::{HttpList, ListError, ListedMac, MacList};
use postlab_core::helpers::Helpers;
use postlab_core::hosts::HttpProbe;
use postlab_core::jobs::TrainSettings;
use postlab_core::launcher::{Mode, PythonLauncher};
use postlab_core::paths::AppPaths;
use postlab_core::power::PowerState;
use postlab_core::process::ProcessRunner;
use postlab_core::secrets::MemorySecrets;
use postlab_core::settings::{Page, Settings, SettingsData};
use postlab_core::sharing::LocalEngine;
use postlab_core::view::*;

/// The service, until it's "down".
struct Service {
    list: HttpList,
    down: Arc<AtomicBool>,
}

impl Service {
    fn up(&self) -> Result<&HttpList, ListError> {
        if self.down.load(Ordering::SeqCst) { Err(ListError::Failed) } else { Ok(&self.list) }
    }
}

impl MacList for Service {
    fn announce(&self, token: &str, mac: &ListedMac) -> Result<(), ListError> {
        self.up()?.announce(token, mac)
    }
    fn withdraw(&self, token: &str) -> Result<(), ListError> {
        self.up()?.withdraw(token)
    }
    fn others(&self, token: &str) -> Result<Vec<ListedMac>, ListError> {
        self.up()?.others(token)
    }
}

struct PostLab {
    app: App,
    seen: Arc<Mutex<Vec<Part>>>,
    _dir: TempDir,
}

/// The engine as it is, but also on a battery that's nearly empty: this is about finding Macs.
const ENGINE: &str = "import runpy, sys; import postlab.engine.guards as g; g.START_FROM_PERCENT = 0; \
                      sys.argv[0] = 'postlab.engine'; runpy.run_module('postlab.engine', run_name='__main__')";

fn open(down: &Arc<AtomicBool>) -> PostLab {
    let dir = TempDir::new();
    let project = Path::new(env!("CARGO_MANIFEST_DIR")).join("../../../python").canonicalize().unwrap();
    let python = std::env::var("POSTLAB_TEST_PYTHON").map_or_else(|_| project.join(".venv/bin/python"), PathBuf::from);
    let mut base_env: postlab_core::launcher::Env = std::env::vars().collect();
    base_env
        .entry("HF_HOME".into())
        .or_insert_with(|| format!("{}/.cache/huggingface", std::env::var("HOME").unwrap()));
    base_env.insert("HOME".into(), dir.0.display().to_string());
    let launcher = PythonLauncher { mode: Mode::Runtime { python }, parent_pid: std::process::id(), base_env };
    let paths = AppPaths::new(&dir.0);
    let logs = dir.0.clone();
    let command = move |module: &str, args: Vec<String>| {
        let mut command = launcher.command(module, &args, Some(logs.join(format!("{module}.log"))));
        if module == "postlab.engine" {
            let port = command.args.iter().position(|arg| arg == "--port").unwrap() + 1;
            command.args[port] = "0".into(); // there are two on this Mac
            let run = command.args.iter().position(|arg| arg == "-m").unwrap();
            command.args.splice(run..run + 2, ["-c".into(), ENGINE.into()]);
        }
        command
    };
    let url = std::env::var("POSTLAB_LIST_URL").expect("POSTLAB_LIST_URL: see the top of this file");
    let config = Config {
        helpers: Helpers {
            runner: ProcessRunner::new(Duration::from_secs(3)),
            command: Arc::new(command),
            run_dir: paths.run(),
        },
        paths,
        settings: Settings::in_memory(SettingsData { only_on_power: false, ..SettingsData::default() }),
        keys: Arc::<MemorySecrets>::default(),
        setup: SetupConfig::NotNeeded,
        sample: project.join("src/postlab/recipes/data/pirate_toy.jsonl"),
        package: project.clone(),
        version: "0.5.0".into(),
        probe: Arc::new(HttpProbe::default()),
        list: Some(Arc::new(Service { list: HttpList::new(&url), down: down.clone() })),
        office: None,
        engine: Arc::new(LocalEngine),
        power: FakePower::new(PowerState::Ac, Some(80)),
        sleep: Arc::<FakeSleep>::default(),
        chip: "Apple M2".into(),
        memory_gb: 8.0,
        held: false,
        login: None,
    };
    let seen = Arc::<Mutex<Vec<Part>>>::default();
    let page = seen.clone();
    let app = App::new(config, move |part| {
        let mut seen = page.lock().unwrap();
        seen.retain(|old| std::mem::discriminant(old) != std::mem::discriminant(&part));
        seen.push(part);
    });
    PostLab { app, seen, _dir: dir }
}

macro_rules! shown {
    ($postlab:expr, $part:ident) => {
        $postlab
            .seen
            .lock()
            .unwrap()
            .iter()
            .find_map(|part| if let Part::$part(view) = part { Some(view.clone()) } else { None })
    };
}

impl PostLab {
    fn free_hosts(&self) -> usize {
        shown!(self, Hosts).unwrap_or_default().iter().filter(|host| host.can_take_jobs).count()
    }

    fn is_ready_to_train(&self) -> bool {
        shown!(self, Draft).is_some_and(|draft| draft.missing.is_none())
    }

    fn fill_in(&self, steps: u32) {
        self.app.show_page(Page::NewJob);
        let settings = Some(TrainSettings { steps, batch_size: 2, ..TrainSettings::default() });
        self.app.change_draft(DraftChange { settings, ..DraftChange::default() });
        self.app.use_sample();
    }

    fn job(&self) -> Option<Box<JobView>> {
        shown!(self, Job).flatten()
    }
}

impl Drop for PostLab {
    fn drop(&mut self) {
        self.app.shut_down();
    }
}

#[test]
#[ignore = "runs real engines, and needs the internet and the local service"]
fn macs_find_each_other_and_two_jobs_run_on_two_of_them() {
    let within = |seconds, what: &str, condition: &mut dyn FnMut() -> bool| {
        let began = Instant::now();
        wait_up_to(Duration::from_secs(seconds), what, condition);
        println!("{what}: {:.1} s", began.elapsed().as_secs_f64());
    };
    let down = Arc::<AtomicBool>::default();
    let hosts = [open(&down), open(&down)];
    let renters = [open(&down), open(&down)];
    hosts.iter().for_each(|host| host.app.begin(Page::Share, true));
    renters.iter().for_each(|renter| renter.app.begin(Page::NewJob, false));
    within(60, "both renters see both hosts", &mut || renters.iter().all(|r| r.free_hosts() == 2));

    // Both press Train at the same moment, and both would pick the same Mac.
    renters.iter().for_each(|renter| renter.fill_in(3));
    within(60, "both can train", &mut || renters.iter().all(PostLab::is_ready_to_train));
    std::thread::scope(|both| renters.iter().for_each(|renter| drop(both.spawn(|| renter.app.train()))));
    within(300, "both jobs are over", &mut || renters.iter().all(|r| r.job().is_some_and(|job| !job.running)));
    let jobs = renters.each_ref().map(|renter| renter.job().unwrap());
    for job in &jobs {
        println!("{} on {}: {:?} {:?}", job.status, job.host_name, job.notes, job.failure);
    }
    assert!(jobs.iter().all(|job| job.done && job.step == 3));
    let used = |i: usize| {
        shown!(renters[i], Hosts)
            .unwrap()
            .iter()
            .find(|h| Some(&h.id) == jobs[i].host_id.as_ref())
            .unwrap()
            .endpoint_id
            .clone()
    };
    assert_ne!(used(0), used(1), "each on its own Mac");
    for (renter, job) in renters.iter().zip(&jobs) {
        renter.app.finish_job(&job.id);
    }
    renters.iter().for_each(|renter| renter.app.show_page(Page::NewJob));
    within(60, "both hosts are free again", &mut || renters.iter().all(|r| r.free_hosts() == 2));

    // New key: nobody has to do anything.
    let old = hosts[0].app.pairing_code();
    hosts[0].app.new_key();
    within(30, "there's a new code", &mut || hosts[0].app.pairing_code().is_some_and(|new| Some(new) != old));
    within(60, "and both hosts can take jobs", &mut || {
        renters[0].app.show_page(Page::NewJob);
        std::thread::sleep(Duration::from_millis(500));
        renters[0].free_hosts() == 2
    });

    // Sharing off.
    hosts[1].app.set_sharing(false, true);
    within(30, "the host is gone from the list", &mut || {
        renters[0].app.show_page(Page::NewJob);
        std::thread::sleep(Duration::from_millis(500));
        shown!(renters[0], Hosts).unwrap().len() == 1
    });

    // The service down: a Mac that's known still works.
    down.store(true, Ordering::SeqCst);
    renters[0].app.show_page(Page::NewJob);
    within(20, "it says the list can't be read", &mut || shown!(renters[0], App).unwrap().list_problem.is_some());
    renters[0].fill_in(2);
    within(60, "it can still train", &mut || renters[0].is_ready_to_train());
    renters[0].app.train();
    within(200, "that job is done", &mut || renters[0].job().is_some_and(|job| job.done));
}
