mod common;

use common::*;
use postlab_core::settings::{Page, Settings};
use postlab_core::window::{Screen, quit_warning};

#[test]
fn the_first_screen_follows_setup() {
    assert_eq!(Screen::new(false, false), Screen::Welcome); // it's being installed
    assert_eq!(Screen::new(true, false), Screen::Setup); // it was before, so this is an update
    assert_eq!((Screen::new(false, true), Screen::new(true, true)), (Screen::Home, Screen::Home));
}

#[test]
fn quitting_asks_only_when_a_job_would_be_lost() {
    assert_eq!(quit_warning(false, false, false), None);
    assert!(quit_warning(true, false, false).unwrap().contains("friend's job"));
    let mine = quit_warning(false, true, false).unwrap();
    // Not that its host stays busy: PostLab closes what it left there (SPEC-app-rent).
    assert!(mine.contains("Your fine-tune") && !mine.contains("30 minutes"));
    assert!(quit_warning(false, true, true).unwrap().contains("start again from the last state"));
    assert!(quit_warning(true, true, false).unwrap().contains("friend's job"));
}

#[test]
fn the_last_page_is_remembered() {
    assert_eq!(serde_json::from_str::<Page>(r#""hosts""#).unwrap(), Page::Network); // as 0.5 called it
    let dir = TempDir::new();
    let open = || Settings::open(dir.join("settings.json"));
    assert!(!open().get().started && open().get().page == Page::Start);
    open().update(|s| (s.started, s.page) = (true, Page::Share));
    assert!(open().get().started && open().get().page == Page::Share);
}
