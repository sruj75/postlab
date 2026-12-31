mod common;

use std::fs;

use common::*;
use postlab_core::applog::{self, AppLog};
use postlab_core::paths::AppPaths;

fn log(dir: &TempDir) -> (AppLog, impl Fn() -> String) {
    let log = AppLog::new(&AppPaths::new(&dir.0));
    let path = log.path();
    (log, move || fs::read_to_string(&path).unwrap_or_default())
}

#[test]
fn it_says_which_version_ran_on_what() {
    let dir = TempDir::new();
    let (log, text) = log(&dir);
    log.opened("0.5.0", "by hand");
    let text = text();
    assert!(text.contains("=== PostLab 0.5.0 opened by hand") && text.contains(" GB"), "{text}");
    #[cfg(target_os = "macos")]
    assert!(text.contains("macOS 1") || text.contains("macOS 2"), "{text}");
}

#[test]
fn closing_properly_is_not_a_crash() {
    let dir = TempDir::new();
    let (log, text) = log(&dir);
    log.opened("0.5.0", "by hand");
    log.closed();
    log.opened("0.5.1", "in the background");
    assert!(text().contains("closed") && !text().contains("!!!"), "{}", text());
}

#[test]
fn a_version_that_did_not_close_is_named_with_the_systems_report() {
    let dir = TempDir::new();
    let reports = postlab_core::platform::crash_reports(&dir.0);
    fs::create_dir_all(&reports).unwrap();
    fs::write(reports.join("PostLab-before.ips"), "").unwrap();
    std::thread::sleep(std::time::Duration::from_millis(20));
    let (log, text) = log(&dir);
    log.opened("0.5.0", "by hand");
    std::thread::sleep(std::time::Duration::from_millis(20));
    fs::write(reports.join("PostLab-2026.ips"), "").unwrap();
    fs::write(reports.join("Other-2026.ips"), "").unwrap();
    log.opened("0.5.1", "by hand");
    let text = text();
    assert!(text.contains("!!! PostLab didn't close properly: 0.5.0"), "{text}");
    assert!(text.contains("PostLab-2026.ips"), "{text}");
    assert!(!text.contains("before.ips") && !text.contains("Other"), "{text}");
}

#[test]
fn logs_go_after_two_weeks_and_nothing_else_does() {
    let dir = TempDir::new();
    let files = [
        "postlab.app-2026-12-17.log",    // 14 days
        "postlab.engine-2026-12-18.log", // 13
        "postlab.engine-2026-12-16.log", // 15
        "postlab.gone.module-2025-01-01.log",
        "setup.log",
        "postlab.engine-2026-12-16.txt",
        "notes-2020-01-01.log",
        "postlab.engine-somewhere.log",
        "é-2020-01-01.log",
    ];
    for file in files {
        fs::write(dir.join(file), "x").unwrap();
    }
    applog::delete_old(&dir.0, time::macros::date!(2026 - 12 - 31));
    let gone: Vec<_> = files.into_iter().filter(|file| !dir.join(file).exists()).collect();
    assert_eq!(gone, ["postlab.engine-2026-12-16.log", "postlab.gone.module-2025-01-01.log"]);
    applog::delete_old(&dir.join("nowhere"), time::macros::date!(2026 - 12 - 31));
}

#[test]
fn a_crash_in_any_thread_is_written_down() {
    let dir = TempDir::new();
    let (_, text) = log(&dir);
    applog::start(&AppPaths::new(&dir.0), "0.5.0", "by hand"); // once per process, so in one test only
    let _ = std::thread::Builder::new().name("updates".into()).spawn(|| panic!("no bundle")).unwrap().join();
    let _ = std::panic::take_hook();
    let text = text();
    assert!(text.contains("!!! crash in thread updates") && text.contains("no bundle"), "{text}");
    assert!(text.contains("applog.rs:"), "{text}");
}
