mod common;

use std::io;
use std::path::Path;
use std::time::Duration;

use common::*;
use postlab_core::paths::AppPaths;
use postlab_core::platform;
use postlab_core::process::{Command, ProcessRunner};
use postlab_core::setup::{Bundle, KEPT_LINES, Layout, Phase, Setup, Stamp, Step, plan, sha256};

fn stamp(app_version: &str, wheel_sha256: &str) -> Stamp {
    Stamp { app_version: app_version.into(), wheel_sha256: wheel_sha256.into() }
}

fn expected() -> Stamp {
    stamp("0.1.0", "abc123")
}

/// A step that runs a shell snippet, so tests decide its output and exit code.
fn step(title: &str, script: String) -> Step {
    Step { title: title.into(), command: Command { merge_stderr: true, ..sh(&script) }, prepare: None }
}

/// A runtime folder of its own, with a space in its path like "Application Support".
struct Fixture {
    dir: TempDir,
    layout: Layout,
    runner: ProcessRunner,
}

impl Fixture {
    fn new() -> Self {
        let dir = TempDir::new();
        let layout = Layout { root: dir.join("run time") };
        Self { dir, layout, runner: ProcessRunner::new(Duration::from_millis(500)) }
    }

    /// As an earlier setup left it.
    fn installed(stamp: Option<Stamp>) -> Self {
        let f = Self::new();
        make_program(&f.layout.venv_python());
        if let Some(stamp) = stamp {
            stamp.write(&f.layout.stamp()).unwrap();
        }
        f
    }

    fn path(&self, name: &str) -> String {
        self.dir.join(name).display().to_string()
    }

    fn read(&self, name: &str) -> String {
        std::fs::read_to_string(self.dir.join(name)).unwrap_or_default()
    }

    fn setup(&self, steps: Vec<Step>) -> Setup {
        let log = self.dir.join("logs/setup.log");
        Setup::new(self.runner.clone(), self.layout.clone(), expected(), steps, log, unwatched())
    }

    /// Runs the steps, and says how that ended.
    fn run(&self, steps: Vec<Step>) -> (Setup, Phase) {
        let setup = self.setup(steps);
        setup.start();
        let phase = ended(&setup);
        (setup, phase)
    }
}

fn ended(setup: &Setup) -> Phase {
    wait_until("setup has ended", || !matches!(setup.phase(), Phase::Running { .. }));
    setup.phase()
}

fn make_program(path: &Path) {
    use std::os::unix::fs::PermissionsExt;
    std::fs::create_dir_all(path.parent().unwrap()).unwrap();
    std::fs::write(path, "old").unwrap();
    std::fs::set_permissions(path, std::fs::Permissions::from_mode(0o755)).unwrap();
}

// The stamp

#[test]
fn a_stamp_reads_back() {
    let dir = TempDir::new();
    let path = dir.join("stamp.json");
    expected().write(&path).unwrap();
    // 0.2 wrote the same, so updating from it doesn't set up again without need.
    let json: serde_json::Value = serde_json::from_slice(&std::fs::read(&path).unwrap()).unwrap();
    assert_eq!(json, serde_json::json!({ "app_version": "0.1.0", "wheel_sha256": "abc123" }));
    assert_eq!(Stamp::read(&path), Some(expected()));
    assert_eq!(Stamp::read(&dir.join("missing.json")), None);
    std::fs::write(&path, "{not json").unwrap();
    assert_eq!(Stamp::read(&path), None);
}

#[test]
fn ready_needs_a_matching_stamp_and_an_interpreter() {
    assert!(!Fixture::new().layout.is_ready_for(&expected()));
    let Fixture { layout, dir: _dir, .. } = Fixture::installed(Some(expected()));
    assert!(layout.is_ready_for(&expected()));
    assert!(!layout.is_ready_for(&stamp("0.2.0", "abc123")));
    assert!(!layout.is_ready_for(&stamp("0.1.0", "def456")));
    std::fs::remove_file(layout.venv_python()).unwrap();
    assert!(!layout.is_ready_for(&expected()));
}

#[test]
fn a_files_hash_agrees_with_shasum() {
    let dir = TempDir::new();
    let path = dir.join("w.whl");
    std::fs::write(&path, (0..3_000_000u32).map(|i| (i % 251) as u8).collect::<Vec<_>>()).unwrap();
    let out = std::process::Command::new("/usr/bin/shasum").args(["-a", "256"]).arg(&path).output().unwrap();
    let theirs = String::from_utf8(out.stdout).unwrap();
    assert_eq!(Some(sha256(&path).unwrap().as_str()), theirs.split(' ').next());
}

// Running it

#[test]
fn a_matching_stamp_skips_setup() {
    let f = Fixture::installed(Some(expected()));
    let setup = f.setup(vec![step("one", format!("touch '{}'", f.path("ran")))]);
    assert_eq!(setup.phase(), Phase::Ready); // known at once: the first page doesn't flash by
    setup.start();
    std::thread::sleep(Duration::from_millis(50));
    assert_eq!(setup.phase(), Phase::Ready);
    assert!(!f.dir.join("ran").exists() && f.layout.venv_python().exists());
}

#[test]
fn another_stamp_or_none_runs_every_step_then_stamps() {
    for old in [None, Some(stamp("0.0.9", "abc123")), Some(stamp("0.1.0", "old"))] {
        let f = Fixture::installed(old);
        let (order, venv) = (f.path("order"), f.layout.venv());
        let (_, phase) = f.run(vec![
            // The old environment is gone before step 1, so nothing stale survives an update.
            step("one", format!("test -e '{}' || echo clean >> '{order}'", venv.display())),
            step("two", format!("echo 2 >> '{order}'")),
            step("three", format!("echo 3 >> '{order}'")),
        ]);
        assert_eq!(phase, Phase::Ready);
        assert_eq!(f.read("order"), "clean\n2\n3\n");
        assert_eq!(Stamp::read(&f.layout.stamp()), Some(expected()));
    }
}

#[test]
fn a_failing_step_shows_itself_and_the_last_50_lines() {
    let f = Fixture::new();
    let many = "i=1; while [ $i -le 80 ]; do echo line $i; i=$((i+1)); done; echo 'error: dns' >&2; exit 7";
    let (setup, phase) = f.run(vec![
        step("Install Python", "echo fine".into()),
        // Both stdout and stderr, like uv when the network is down.
        step("Create the environment", many.into()),
        step("Install packages", format!("touch '{}'", f.path("third-ran"))),
    ]);
    assert_eq!(phase, Phase::Failed { step: 1, message: "sh exited with code 7".into() });
    let lines = setup.recent_lines();
    assert_eq!(lines.len(), KEPT_LINES);
    assert_eq!((lines[0].as_str(), lines[49].as_str()), ("line 32", "error: dns"));
    assert!(!f.dir.join("third-ran").exists());
    assert_eq!(Stamp::read(&f.layout.stamp()), None);
    let log = f.read("logs/setup.log");
    for text in ["line 1\n", "error: dns", "Create the environment"] {
        assert!(log.contains(text), "{text}");
    }
}

/// What uv 0.14.0 printed on a clean Mac, first without internet and then with a full disk.
#[test]
fn no_internet_and_a_full_disk_are_said_in_plain_words() {
    let offline = "error: Failed to install cpython-3.11.18-macos-aarch64-none\n  cause: error sending request for url (https://github.com/x)\n  cause: operation timed out";
    let full = "error: Failed to write to the client cache\n  cause: failed to write to file `/x/.tmp`: No space left on device (os error 28)";
    for (output, words) in [(offline, "internet"), (full, "disk is full")] {
        let (_, phase) = Fixture::new().run(vec![step("one", format!("echo '{output}'; exit 2"))]);
        let Phase::Failed { step: 0, message } = phase else { panic!("{phase:?}") };
        assert!(message.contains(words) && !message.contains("exited"), "{message}");
    }
}

#[test]
fn trying_again_starts_from_the_first_step() {
    let f = Fixture::new();
    let (order, online) = (f.path("order"), f.path("online"));
    let (setup, phase) = f.run(vec![
        step("one", format!("echo 1 >> '{order}'")),
        step("two", format!("test -e '{online}' || {{ echo offline; exit 1; }}; echo 2 >> '{order}'")),
    ]);
    assert!(matches!(phase, Phase::Failed { step: 1, .. }));
    std::fs::write(&online, "").unwrap();
    setup.start();
    assert_eq!(ended(&setup), Phase::Ready);
    assert!(!setup.recent_lines().contains(&"offline".to_string()));
    assert_eq!(f.read("order"), "1\n1\n2\n");
}

#[test]
fn a_failing_preparation_fails_its_step() {
    let f = Fixture::new();
    let mut two = step("two", "true".into());
    two.prepare = Some(Box::new(|| Err(io::Error::other("boom"))));
    let (_, phase) = f.run(vec![step("one", "true".into()), two]);
    assert_eq!(phase, Phase::Failed { step: 1, message: "boom".into() });
}

#[test]
fn a_missing_uv_fails_the_first_step() {
    let mut one = step("one", String::new());
    one.command.program = "/nonexistent/uv".into();
    let (_, phase) = Fixture::new().run(vec![one]);
    let Phase::Failed { step: 0, message } = phase else { panic!("{phase:?}") };
    assert!(message.starts_with("could not start /nonexistent/uv: "));
}

/// Quitting stops the step, which then looks like it ended well: that's not an installed Python.
#[test]
fn quitting_mid_setup_never_counts_as_done() {
    let f = Fixture::new();
    let setup = f.setup(vec![step("one", "echo going; exec sleep 30".into())]);
    setup.start();
    wait_until("it's going", || !setup.recent_lines().is_empty());
    f.runner.stop_all(Duration::from_secs(1));
    assert!(matches!(ended(&setup), Phase::Failed { step: 0, .. }));
    assert_eq!(Stamp::read(&f.layout.stamp()), None);
}

// The real steps

#[test]
fn the_plan_runs_the_bundled_uv_pinned_and_apart() {
    let dir = TempDir::new();
    let layout = Layout { root: dir.join("runtime") };
    let resources = dir.join("PostLab 2.app/Contents/Resources");
    let uv = dir.join("PostLab 2.app/Contents/Helpers/uv");
    std::fs::create_dir_all(resources.join("python")).unwrap();
    assert_eq!(Bundle::find(uv.clone(), &resources), None); // an incomplete app
    let wheel = resources.join("python/postlab-0.1.0-py3-none-any.whl");
    std::fs::write(&wheel, "").unwrap();
    std::fs::write(resources.join("python/requirements.lock"), "httpx==0.28.1 \\\n    --hash=sha256:aaa\n").unwrap();
    make_program(&uv);
    let bundle = Bundle::find(uv.clone(), &resources).unwrap();
    assert_eq!(bundle.wheel, wheel);

    let paths = AppPaths::new(Path::new("/Users/me"));
    let steps = plan(&layout, &bundle, &paths, "f00d");
    let titles: Vec<_> = steps.iter().map(|s| s.title.as_str()).collect();
    assert_eq!(titles, ["Install Python 3.11", "Create the environment", "Install PostLab and PyTorch"]);
    let env = [
        ("HOME", "/Users/me".to_string()),
        ("PATH", "/usr/bin:/bin".into()),
        ("UV_NO_CONFIG", "1".into()),
        ("UV_PYTHON_INSTALL_DIR", layout.python().display().to_string()),
        ("UV_CACHE_DIR", "/Users/me/Library/Caches/PostLab/uv".into()),
    ];
    let env = env.map(|(name, value)| (name.to_string(), value)).into();
    for Step { command, .. } in &steps {
        assert!(command.program == uv && command.merge_stderr && command.env == env);
    }
    let args = |index: usize| steps[index].command.args.join(" ");
    let (venv, python) = (layout.venv(), layout.venv_python());
    let (venv, python, wanted) = (venv.display(), python.display(), layout.requirements());
    assert_eq!(args(0), "python install 3.11 --no-bin --no-progress");
    assert_eq!(args(1), format!("venv {venv} --python 3.11 --managed-python --clear --no-progress"));
    let install = format!("pip install --python {python} --require-hashes -r {} --no-progress", wanted.display());
    assert_eq!(args(2), install);

    assert!(steps[0].prepare.is_none() && steps[1].prepare.is_none());
    steps[2].prepare.as_ref().unwrap()().unwrap();
    // The wheel is pinned by hash too, and its path is an escaped file URL.
    let wheel = wheel.display().to_string().replace(' ', "%20");
    let expected = format!("httpx==0.28.1 \\\n    --hash=sha256:aaa\npostlab @ file://{wheel} --hash=sha256:f00d\n");
    assert_eq!(std::fs::read_to_string(wanted).unwrap(), expected);
    assert!(platform::is_executable(&uv));
}

/// After an update nobody may be there to press Retry.
#[test]
fn a_failed_setup_tries_again_by_itself() {
    let f = Fixture::new();
    make_program(&f.layout.venv_python());
    // The environment is removed first, so the step that works puts an interpreter back.
    let python = f.layout.venv_python();
    let script = format!(
        "echo x >> '{tries}'; [ $(wc -l < '{tries}') -ge 3 ] || exit 2; mkdir -p '{dir}'; cp /bin/sh '{python}'",
        tries = f.path("tries"),
        dir = python.parent().unwrap().display(),
        python = python.display(),
    );
    let steps = vec![step("Install", script)];
    let pace = Duration::from_millis(20);
    let log = f.dir.join("logs/setup.log");
    let setup = Setup::with_pace(f.runner.clone(), f.layout.clone(), expected(), steps, log, unwatched(), pace);
    setup.start();
    wait_until("the third try worked", || setup.phase() == Phase::Ready);
    assert_eq!(f.read("tries").lines().count(), 3);
}
