//! Ported from PythonLauncherTests.swift.
use std::path::Path;

use postlab_core::launcher::{Env, Mode, PythonLauncher};
use postlab_core::paths::AppPaths;

fn env(pairs: &[(&str, &str)]) -> Env {
    pairs.iter().map(|(k, v)| (k.to_string(), v.to_string())).collect()
}

fn launcher(mode: Mode) -> PythonLauncher {
    let base = [("HOME", "/Users/me"), ("PATH", "/usr/bin"), ("SECRET_TOKEN", "x"), ("HF_HOME", "/hf")];
    PythonLauncher { mode, parent_pid: 42, base_env: env(&base) }
}

#[test]
fn dev_mode_runs_the_repo_project_through_uv() {
    let command = launcher(Mode::Dev { project: "/repo/python".into(), uv: "/bin/uv".into() }).command(
        "postlab.engine",
        &["--port".into(), "0".into()],
        None,
    );
    assert_eq!(command.program, Path::new("/bin/uv"));
    let expected = "run --project /repo/python --extra engine --frozen \
                    python -I -m postlab.engine --port 0 --parent-pid 42";
    assert_eq!(command.args.join(" "), expected);
    // Only an allowlist of variables reaches Python; nothing else leaks from the app.
    let allowed = [
        ("HOME", "/Users/me"),
        ("PATH", "/usr/bin:/bin"),
        ("HF_HOME", "/hf"),
        ("TRANSFORMERS_NO_ADVISORY_WARNINGS", "1"),
    ];
    assert_eq!(command.env, env(&allowed));
}

#[test]
fn the_installed_app_runs_its_own_python() {
    let command = launcher(Mode::Runtime { python: "/r/python3".into() }).command("postlab.link", &[], None);
    assert_eq!(command.program, Path::new("/r/python3"));
    assert_eq!(command.args.join(" "), "-I -m postlab.link --parent-pid 42");
}

#[test]
fn dev_mode_comes_from_the_environment() {
    let dev = env(&[("POSTLAB_DEV_PYTHON_PROJECT", "/repo/python"), ("HOME", "/Users/me")]);
    let uv = Path::new("/app/uv");
    assert_eq!(Mode::from_env(&dev, Some(uv)), Some(Mode::Dev { project: "/repo/python".into(), uv: uv.into() }));
    assert!(matches!(Mode::from_env(&dev, None), Some(Mode::Dev { uv, .. }) if uv.ends_with("uv")));
    assert_eq!(Mode::from_env(&env(&[("HOME", "/x")]), None), None);
    assert_eq!(Mode::from_env(&env(&[("POSTLAB_DEV_PYTHON_PROJECT", "")]), None), None);
}

#[test]
fn files_stay_where_the_swift_app_put_them() {
    let paths = AppPaths::new(Path::new("/Users/me"));
    let support = Path::new("/Users/me/Library/Application Support/PostLab");
    assert_eq!(paths.support, support);
    assert_eq!(paths.run(), support.join("run"));
    assert_eq!(paths.rent_jobs(), support.join("rent/jobs"));
    assert_eq!(paths.runtime(), support.join("runtime"));
    assert_eq!(paths.uv_cache, Path::new("/Users/me/Library/Caches/PostLab/uv"));
    let log = paths.log("postlab.engine");
    let name = log.file_name().unwrap().to_str().unwrap();
    assert_eq!(log.parent().unwrap(), Path::new("/Users/me/Library/Logs/PostLab"));
    assert!(name.starts_with("postlab.engine-20") && name.len() == "postlab.engine-2026-01-02.log".len(), "{name}");
}
