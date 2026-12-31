mod common;

use std::time::{Duration, Instant};

use common::FakeSpare;
use postlab_core::platform::{Rect, SystemSpare, fills_a_screen};
use postlab_core::spare::{Owner, Spare, room_gb};

#[test]
fn away_after_5_minutes_and_back_after_two_looks() {
    let (mac, mut owner, start) = (FakeSpare::default(), Owner::default(), Instant::now());
    let mut look = |at: u64, quiet: f64, watched: bool| {
        mac.quiet_for(Duration::from_secs_f64(quiet));
        mac.watched(watched);
        owner.is_here(&mac, start + Duration::from_secs(at))
    };
    assert!(look(0, 299.0, false));
    assert!(look(2, 301.0, true)); // a call, or a film
    assert!(!look(4, 303.0, false));
    assert!(!look(6, 0.5, false)); // a cat
    assert!(!look(8, 2.6, false)); // the same touch still, and it ends there
    assert!(!look(30, 25.0, true)); // an alarm, a screen saver: whoever isn't there didn't come back by it
    assert!(!look(32, 1.0, false));
    assert!(look(34, 0.1, false));
    assert!(look(36, 2.0, false));
}

#[test]
fn what_others_can_have_is_said_in_steps() {
    assert_eq!(room_gb(5.3, 12.0, None), 5.0);
    assert_eq!(room_gb(5.6, 12.0, Some(5.0)), 5.0); // not worth telling
    assert_eq!(room_gb(5.8, 12.0, Some(5.0)), 5.5);
    assert_eq!(room_gb(4.9, 12.0, Some(5.0)), 4.5); // less, at once
    assert_eq!(room_gb(20.0, 11.8, Some(5.0)), 11.8);
    assert_eq!(room_gb(0.2, 11.8, None), 0.0);
}

#[test]
fn a_window_that_fills_a_screen() {
    let rect = |x, y, width, height| Rect { x, y, width, height };
    let screens = [rect(0.0, 0.0, 1440.0, 900.0), rect(1440.0, 0.0, 2560.0, 1440.0)];
    let bars = [(24, rect(0.0, 0.0, 1440.0, 25.0)), (24, rect(1440.0, 0.0, 2560.0, 25.0))];
    let film = (0, rect(1440.0, 0.0, 2560.0, 1440.0));
    let large = (0, rect(0.0, 25.0, 1440.0, 875.0));
    assert!(!fills_a_screen(&[bars[0], bars[1], large], &screens)); // only as large as it can be
    assert!(!fills_a_screen(&[bars[0], bars[1], film], &screens));
    assert!(fills_a_screen(&[bars[0], film], &screens));
    assert!(!fills_a_screen(&[bars[0], (25, film.1)], &screens)); // not an app's
    assert!(!fills_a_screen(&[], &screens));
}

/// What this Mac says about itself makes sense. Where nobody has ever logged in there are no windows.
#[test]
fn this_mac() {
    let free = SystemSpare.free_gb();
    assert!(free > 0.0 && free < postlab_core::platform::memory_gb(), "{free}");
    SystemSpare.is_watched();
    println!("quiet for {:?}, watched: {}, {free:.1} GB free", SystemSpare.quiet_for(), SystemSpare.is_watched());
}
