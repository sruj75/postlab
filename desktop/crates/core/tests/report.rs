//! What may never be in a report: people see it before they send it, but few read every line.

mod common;

use std::fs;
use std::path::Path;

use common::*;
use postlab_core::report::{self, Names, Part};

const KEY: &str = "kJ8vQ2mZ_x4LrT9wYb7NcE1sHd5GfA3uPi6oVn0-RqM";
const MAC: &str = "3f9a1c5e7b2d4f6081a3c5e7092b4d6f8091a2b3c4d5e6f708192a3b4c5d6e7f";

fn cleaned(line: &str) -> String {
    let others = ["Asha\u{2019}s Air", "Asha\u{2019}s Air Pro", "Ed", "Mac", "MacBook Air", ""].map(String::from);
    let names = Names::new(Path::new("/Users/srujan"), "Srujan's Air", others);
    let report = report::write(&[Part { title: "A log".into(), lines: vec![line.into()] }], &names);
    report.strip_prefix("## A log\n").unwrap().trim_end().to_string()
}

#[test]
fn names_are_taken_out() {
    for (line, shown) in [
        ("/Users/srujan/Library/Logs/PostLab", "~/Library/Logs/PostLab"),
        ("/Volumes/T9/srujan/x.py", "/Volumes/T9/you/x.py"),
        (r#"File "/Users/asha.k/a b.py", line 3"#, r#"File "~/a b.py", line 3"#),
        ("Srujan's Air lends", "this Mac lends"),
        ("Asha\u{2019}s Air left, Asha\u{2019}s Air Pro stays", "Mac 1 left, Mac 2 stays"),
        (r#"{"host": "Asha\u2019s Air"}"#, r#"{"host": "Mac 1"}"#),
        ("Ed asked, and Edited it", "Mac 3 asked, and Edited it"),
        ("This Mac is a MacBook Air", "This Mac is a Mac 4"),
    ] {
        assert_eq!(cleaned(line), shown);
    }
}

#[test]
fn keys_links_and_addresses_are_taken_out() {
    for (line, shown) in [
        (format!("Bearer {KEY}"), "Bearer …"),
        (format!("api_key=tml-{KEY}, next"), "api_key=…, next"),
        ("the key tml-short".into(), "the key …"),
        (format!("https://postlab.example/join#{KEY}{KEY}"), "https://postlab.example/join#…"),
        (format!("postlab://join/{KEY}"), "postlab://join/…"),
        (format!("postlab://connect#1.{KEY}.{KEY}.QXNoYSdzIEFpcg: opened"), "postlab://connect#1.…: opened"),
        (format!("{MAC}: gone"), "…: gone"),
        (format!("/run/{MAC}.sock"), "/run/…"),
        ("from 192.168.1.20:51820.".into(), "from …."),
        ("http://10.0.0.7:8000/v1 refused".into(), "… refused"),
        ("[fe80::1c2b:3d4e]:9000".into(), "[…]:9000"),
        ("srujan@example.com".into(), "…"),
        ("Srujans-Air.local answered".into(), "… answered"),
        (
            "lr\n  Input should be a number [type=x, input_value='my secret, text', input_type=str]".into(),
            "lr\n  Input should be a number [type=x, input_value=…, input_type=str]",
        ),
        ("input_value={'text': 'cut off".into(), "input_value=…"),
    ] {
        assert_eq!(cleaned(&line), shown);
    }
}

#[test]
fn what_helps_stays() {
    for line in [
        "2026-12-31T12:55:23.123456Z === PostLab 0.7.0 opened by hand, 26.5.2, Apple M2, 8 GB",
        "http://127.0.0.1:8790/healthz answered 503",
        "mlx-community/Qwen2.5-0.5B-Instruct-4bit, session s_abc123, run j_20261231_1a2b3c",
        r#"  File "~/Library/Application Support/PostLab/runtime/lib/engine/session.py", line 326, in step"#,
        "   3: postlab_core::applog::start",
        "x² ≥ 1: größer 🙂",
    ] {
        assert_eq!(cleaned(line), line);
    }
}

#[test]
fn it_has_the_end_of_the_newest_log() {
    let dir = TempDir::new();
    let lines: Vec<_> = (0..100).map(|i| format!("line {i}")).collect();
    fs::write(dir.join("postlab.engine-2026-12-30.log"), lines.join("\n")).unwrap();
    fs::write(dir.join("postlab.engine-2026-12-09.log"), "old").unwrap();
    fs::write(dir.join("postlab.engine.other-2026-12-31.log"), "other").unwrap();
    let end = report::end_of_log(&dir.0, "postlab.engine");
    assert_eq!((end.len(), end[0].as_str(), end[39].as_str()), (40, "line 60", "line 99"));
    assert!(report::end_of_log(&dir.0, "postlab.app").is_empty());
    fs::write(dir.join("postlab.link-2026-12-31.log"), "one\nFetching: 0%\rFetching: 50%\rFetching: 100%\n").unwrap();
    assert_eq!(report::end_of_log(&dir.0, "postlab.link"), ["one", "Fetching: 100%"]);
}
