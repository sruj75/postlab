#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]

mod commands;
mod menus;
mod quit;

use postlab_core::app::{App, Config};
use postlab_core::platform;
use postlab_core::view::Part;
use tauri::{AppHandle, Emitter, Manager, RunEvent, WindowEvent};

fn main() {
    tauri::Builder::default()
        .plugin(tauri_plugin_single_instance::init(|app, _, _| open_window(app)))
        .plugin(tauri_plugin_dialog::init())
        .plugin(tauri_plugin_clipboard_manager::init())
        .menu(menus::app_menu)
        .on_menu_event(|app, event| menus::chosen(app, &event))
        .invoke_handler(tauri::generate_handler![
            commands::view,
            commands::act,
            commands::choose_dataset,
            commands::save_adapter,
            commands::show_job,
            commands::show_log,
            commands::copy_code,
            commands::log_tail,
        ])
        .setup(|app| {
            app.manage(menus::Status::new(app.handle())?);
            app.manage(start_core(app.handle())?);
            quit::ask_before_quitting(app.handle());
            Ok(())
        })
        .on_window_event(|window, event| {
            // Closing the window keeps PostLab, and sharing, running (SPEC-app-window).
            if let WindowEvent::CloseRequested { api, .. } = event {
                api.prevent_close();
                let _ = window.hide();
                window.state::<App>().set_visible(false);
            }
        })
        .build(tauri::generate_context!())
        .expect("PostLab couldn't start")
        .run(|app, event| match event {
            RunEvent::Reopen { .. } => open_window(app),
            RunEvent::Exit => app.state::<App>().shut_down(),
            _ => {}
        });
}

fn start_core(app: &AppHandle) -> tauri::Result<App> {
    let env = std::env::vars_os().filter_map(|(k, v)| Some((k.into_string().ok()?, v.into_string().ok()?))).collect();
    let resources = app.path().resource_dir()?;
    let uv = resources.join("../Helpers/uv");
    let (id, version) = (&app.config().identifier, app.package_info().version.to_string());
    let config = Config::real(&platform::home(), env, &resources, uv, id, &version);
    let page = app.clone();
    // Nothing to do about an error here: the page or the menu bar is gone.
    Ok(App::new(config, move |part| {
        let _ = match part {
            Part::Menu(view) => {
                // Menus belong to the main thread. Waiting for it here could wait for a click there.
                let app = page.clone();
                page.run_on_main_thread(move || {
                    let _ = app.state::<menus::Status>().show(&app, view);
                })
            }
            part => page.emit("part", part),
        };
    }))
}

fn open_window(app: &AppHandle) {
    app.state::<App>().set_visible(true);
    if let Some(window) = app.get_webview_window("main") {
        let _ = window.show();
        let _ = window.unminimize();
        let _ = window.set_focus();
    }
}
