//! The menu bar icon: the mark's four corners show what sharing is doing, without a word. The
//! pictures in `icons/tray` are drawn by `scripts/tray-icons.swift`.

use std::sync::atomic::{AtomicU64, Ordering};
use std::sync::{Arc, Mutex, mpsc};
use std::thread;
use std::time::Duration;

use postlab_core::sharing::Icon;
use tauri::image::Image;
use tauri::menu::Menu;
use tauri::tray::{TrayIcon, TrayIconBuilder};
use tauri::{AppHandle, include_image};

static ONLINE: [Image<'static>; 1] = [include_image!("icons/tray.png")];
static AWAY: [Image<'static>; 1] = [include_image!("icons/tray/away.png")];
static TRAINING: [Image<'static>; 4] = [
    include_image!("icons/tray/training-1.png"),
    include_image!("icons/tray/training-2.png"),
    include_image!("icons/tray/training-3.png"),
    include_image!("icons/tray/training-4.png"),
];
/// Mostly lit, so that a glance finds the sign.
static ERROR: [Image<'static>; 4] = [
    include_image!("icons/tray/error.png"),
    include_image!("icons/tray/away.png"),
    include_image!("icons/tray/error.png"),
    include_image!("icons/tray/error.png"),
];

/// Slow, as this goes on for as long as a job does, on a busy Mac.
const EVERY: Duration = Duration::from_millis(400);

/// Shown in turn, over and over: training goes round, and an error blinks until it's gone. The
/// last one says it all by itself, for when nothing should move.
fn pictures(icon: Icon) -> &'static [Image<'static>] {
    match icon {
        Icon::Online => &ONLINE,
        Icon::Training => &TRAINING,
        Icon::Away => &AWAY,
        Icon::Error => &ERROR,
    }
}

pub struct MenuBarIcon {
    tray: TrayIcon,
    shown: Mutex<Option<Icon>>,
    /// Goes up with every change, which stops the one before it.
    turn: Arc<AtomicU64>,
}

impl MenuBarIcon {
    pub fn new(app: &AppHandle) -> tauri::Result<Self> {
        let tray = TrayIconBuilder::with_id("status").icon_templated(AWAY[0].clone()).build(app)?;
        Ok(Self { tray, shown: Mutex::default(), turn: Arc::default() })
    }

    pub fn set_menu(&self, menu: Menu<tauri::Wry>) -> tauri::Result<()> {
        self.tray.set_menu(Some(menu))
    }

    /// On the main thread. It comes with every step of a job, so the same icon carries on as it is.
    pub fn show(&self, app: &AppHandle, icon: Icon) -> tauri::Result<()> {
        if self.shown.lock().unwrap_or_else(|e| e.into_inner()).replace(icon) == Some(icon) {
            return Ok(());
        }
        let turn = self.turn.fetch_add(1, Ordering::Relaxed) + 1;
        let pictures = pictures(icon);
        if pictures.len() == 1 || reduces_motion() {
            return self.tray.set_icon_templated(pictures.last().cloned());
        }
        self.tray.set_icon_templated(pictures.first().cloned())?;

        let (app, tray, turns) = (app.clone(), self.tray.clone(), self.turn.clone());
        thread::spawn(move || {
            for step in 1.. {
                thread::sleep(EVERY);
                let (tray, turns) = (tray.clone(), turns.clone());
                let (done, drawn) = mpsc::channel();
                let asked = app.run_on_main_thread(move || {
                    if turns.load(Ordering::Relaxed) == turn {
                        let _ = tray.set_icon_templated(Some(pictures[step % pictures.len()].clone()));
                        let _ = done.send(());
                    }
                });
                // One picture at a time: an open menu can keep the main thread for minutes.
                if asked.is_err() || drawn.recv().is_err() {
                    return;
                }
            }
        });
        Ok(())
    }

    /// The same in words, for the pointer and for VoiceOver.
    pub fn describe(&self, words: String) -> tauri::Result<()> {
        #[cfg(target_os = "macos")]
        {
            use objc2_app_kit::NSAccessibility;
            use objc2_foundation::{MainThreadMarker, NSString};

            let label = words.clone();
            self.tray.with_inner_tray_icon(move |tray| {
                let button = MainThreadMarker::new().and_then(|main| tray.ns_status_item()?.button(main));
                if let Some(button) = button {
                    button.setAccessibilityLabel(Some(&NSString::from_str(&label)));
                }
            })?;
        }
        self.tray.set_tooltip(Some(words))
    }
}

/// Reduce Motion, in System Settings.
fn reduces_motion() -> bool {
    #[cfg(target_os = "macos")]
    return objc2_app_kit::NSWorkspace::sharedWorkspace().accessibilityDisplayShouldReduceMotion();
    #[cfg(not(target_os = "macos"))]
    false
}
