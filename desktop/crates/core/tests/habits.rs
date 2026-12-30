//! What a Mac says about itself besides being free now: whether it tends to stay, how much it helped,
//! and which models it has.

mod common;

use std::fs;

use common::*;
use postlab_core::habits::{Habits, Tends};
use postlab_core::on_disk;
use postlab_core::words::MODELS;

const HOUR: f64 = 3600.0;
const WEEK: f64 = 7.0 * 24.0 * HOUR;
/// Some Monday, in seconds since 1970.
const NOW: f64 = 1_800_000_000.0;

/// Looks once a minute.
fn free(habits: &Habits, from: f64, hours: f64, helps: bool) {
    for minute in 0..=(hours * 60.0) as u32 {
        habits.saw(true, helps, from + f64::from(minute) * 60.0);
    }
}

#[test]
fn it_learns_whether_this_mac_stays_at_this_time_of_the_week() {
    let dir = TempDir::new();
    let habits = Habits::new(dir.join("habits.json"));
    assert_eq!(habits.tends(NOW), Tends::default());
    let evening = NOW + 5.0 * HOUR;
    for week in (1..=4).rev() {
        let then = NOW - f64::from(week) * WEEK;
        free(&habits, then - HOUR, 4.0, false); // at this time it's free for hours
        free(&habits, then + 5.0 * HOUR - 0.7 * HOUR, 1.0, false); // and there it's picked up again soon
    }
    assert!(habits.tends(NOW).stays >= 0.9, "{:?}", habits.tends(NOW));
    assert!(habits.tends(evening).stays <= 0.4, "{:?}", habits.tends(evening));
    // Not known: what's usual.
    assert_eq!(habits.tends(NOW + 12.0 * HOUR).stays, 0.8);
    // PostLab is started again.
    habits.saw(false, false, NOW);
    assert_eq!(Habits::new(dir.join("habits.json")).tends(NOW).stays, habits.tends(NOW).stays);
    // A month later that's over.
    habits.saw(false, false, NOW + 5.0 * WEEK);
    assert_eq!(habits.tends(NOW + WEEK), Tends::default());
}

#[test]
fn a_mac_that_slept_wasnt_free_meanwhile() {
    let dir = TempDir::new();
    let habits = Habits::new(dir.join("habits.json"));
    for week in (1..=4).rev() {
        let then = NOW - f64::from(week) * WEEK;
        free(&habits, then - 0.8 * HOUR, 1.0, false);
        habits.saw(true, false, then + 3.0 * HOUR); // the lid is open again
    }
    assert!(habits.tends(NOW).stays <= 0.4);
}

#[test]
fn it_counts_the_hours_it_worked_for_others_in_the_last_7_days() {
    let dir = TempDir::new();
    let habits = Habits::new(dir.join("habits.json"));
    free(&habits, NOW - 2.0 * WEEK, 5.0, true);
    free(&habits, NOW - 3.0 * 24.0 * HOUR, 2.0, true);
    free(&habits, NOW - 24.0 * HOUR, 4.0, false);
    free(&habits, NOW - HOUR, 1.0, true);
    assert_eq!(habits.tends(NOW).helped_h, 3.0);
}

#[test]
fn only_whole_downloads_of_models_on_offer_are_there() {
    let dir = TempDir::new();
    let write = |file: &str, mb: u64| {
        let file = dir.join(file);
        fs::create_dir_all(file.parent().unwrap()).unwrap();
        fs::File::create(file).unwrap().set_len(mb << 20).unwrap();
    };
    write("hub/models--unsloth--Qwen3-0.6B-bnb-4bit/blobs/a", 512);
    write("hub/models--unsloth--Qwen3-1.7B-bnb-4bit/blobs/b.incomplete", 900);
    write("hub/models--somebody--private/blobs/c", 900);
    write("postlab-parts/unsloth--Qwen3-8B-bnb-4bit/v1/layer-1", 2048);
    write("postlab-parts/unsloth--Qwen3-8B-bnb-4bit/v1/x.coming", 2048);
    let there = on_disk::models(&dir.join(""));
    let there: Vec<_> = there.iter().map(|(id, gb)| (id.as_str(), *gb)).collect();
    assert_eq!(there, [("unsloth/Qwen3-0.6B-bnb-4bit", 0.5), ("unsloth/Qwen3-8B-bnb-4bit", 2.0)]);
    assert!(MODELS.iter().any(|model| model.id == there[0].0));

    // With all of its files there, nothing is left to fetch, however big they are.
    let has = || on_disk::models(&dir.join("")).get("unsloth/Qwen3-1.7B-bnb-4bit").copied();
    let repo = "hub/models--unsloth--Qwen3-1.7B-bnb-4bit";
    write(&format!("{repo}/snapshots/1/config.json"), 0);
    write(&format!("{repo}/snapshots/1/model-00001-of-00002.safetensors"), 100);
    write(&format!("{repo}/snapshots/1/model-00002-of-00002.safetensors"), 100);
    assert_eq!(has(), None); // b is still coming
    fs::remove_file(dir.join(&format!("{repo}/blobs/b.incomplete"))).unwrap();
    let about = MODELS.iter().find(|model| model.id == "unsloth/Qwen3-1.7B-bnb-4bit").unwrap();
    assert!((has().unwrap() - about.weights_gb()).abs() <= 0.05);
    fs::remove_file(dir.join(&format!("{repo}/snapshots/1/model-00002-of-00002.safetensors"))).unwrap();
    assert_eq!(has(), None);
}
