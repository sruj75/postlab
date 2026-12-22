#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]

use std::time::Duration;

use postlab_core::process::ProcessRunner;
use tauri::menu::{Menu, MenuItem};
use tauri::tray::TrayIconBuilder;
use tauri::{AppHandle, Manager, RunEvent, WindowEvent};

fn main() {
    let runner = ProcessRunner::default();
    tauri::Builder::default()
        .plugin(tauri_plugin_single_instance::init(|app, _, _| open_window(app)))
        .plugin(tauri_plugin_dialog::init())
        .plugin(tauri_plugin_clipboard_manager::init())
        .setup(move |app| {
            tray(app.handle())?;
            Ok(())
        })
        .on_window_event(|window, event| {
            // Closing the window keeps PostLab, and sharing, running (SPEC-app-window).
            if let WindowEvent::CloseRequested { api, .. } = event {
                api.prevent_close();
                let _ = window.hide();
            }
        })
        .build(tauri::generate_context!())
        .expect("PostLab couldn't start")
        .run(move |app, event| match event {
            RunEvent::Reopen { .. } => open_window(app),
            RunEvent::Exit => runner.stop_all(Duration::from_secs(2)),
            _ => {}
        });
}

fn open_window(app: &AppHandle) {
    if let Some(window) = app.get_webview_window("main") {
        let _ = window.show();
        let _ = window.unminimize();
        let _ = window.set_focus();
    }
}

fn tray(app: &AppHandle) -> tauri::Result<()> {
    let open = MenuItem::with_id(app, "open", "Open PostLab", true, None::<&str>)?;
    let quit = MenuItem::with_id(app, "quit", "Quit PostLab", true, None::<&str>)?;
    TrayIconBuilder::with_id("status")
        .icon_templated(tauri::include_image!("icons/tray.png"))
        .menu(&Menu::with_items(app, &[&open, &quit])?)
        .on_menu_event(|app, event| match event.id().as_ref() {
            "open" => open_window(app),
            "quit" => app.exit(0),
            _ => {}
        })
        .build(app)?;
    Ok(())
}
