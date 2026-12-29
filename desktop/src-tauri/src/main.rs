#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]

mod commands;
mod menus;
mod quit;
mod updates;

use postlab_core::app::{App, Config};
use postlab_core::applog;
use postlab_core::group::HttpList;
use postlab_core::login::{self, LoginItem};
use postlab_core::mailbox::HttpOffice;
use postlab_core::paths::AppPaths;
use postlab_core::platform;
use postlab_core::view::Part;
use tauri::{AppHandle, Emitter, Manager, RunEvent, WindowEvent};

/// The installed PostLab. Check builds have another ID, and neither open at login nor update.
const BUNDLE_ID: &str = "com.srujan.postlab";

fn main() {
    // Opened by macOS at login, or by an update: no window, and the keyboard stays where it is.
    let is_background = |args: &[String]| args.iter().any(|arg| arg == login::BACKGROUND);
    let background = is_background(&std::env::args().collect::<Vec<_>>());
    let builder = tauri::Builder::default();
    #[cfg(target_os = "macos")]
    let builder = builder.activate_ignoring_other_apps(!background);
    builder
        .plugin(tauri_plugin_single_instance::init(move |app, args, _| {
            if !is_background(&args) {
                open_window(app);
            }
        }))
        .plugin(tauri_plugin_updater::Builder::new().build())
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
            commands::copy_text,
            commands::log_tail,
            commands::update_now,
        ])
        .setup(move |app| {
            let how = if background { "in the background" } else { "by hand" };
            applog::start(&AppPaths::new(&platform::home()), &app.package_info().version.to_string(), how);
            #[cfg(target_os = "macos")]
            if background {
                app.set_activation_policy(tauri::ActivationPolicy::Accessory);
            }
            app.manage(menus::Status::new(app.handle())?);
            let updates = updates::Updates::new(app.handle());
            app.manage(start_core(app.handle(), updates.is_active())?);
            updates.start(app.handle());
            app.manage(updates);
            quit::ask_before_quitting(app.handle());
            if background {
                app.state::<App>().set_visible(false);
            } else {
                open_window(app.handle());
            }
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
            RunEvent::Exit => {
                app.state::<App>().shut_down();
                app.state::<updates::Updates>().install_on_the_way_out();
                applog::end();
            }
            _ => {}
        });
}

fn start_core(app: &AppHandle, held: bool) -> tauri::Result<App> {
    let env = std::env::vars_os().filter_map(|(k, v)| Some((k.into_string().ok()?, v.into_string().ok()?))).collect();
    let resources = app.path().resource_dir()?;
    let uv = resources.join("../Helpers/uv");
    let (id, version) = (&app.config().identifier, app.package_info().version.to_string());
    let home = platform::home();
    let mut config = Config::real(&home, env, &resources, uv, id, &version);
    config.held = held;
    let program = std::env::current_exe().ok().filter(|_| id == BUNDLE_ID);
    // The list of Macs this build was made for (`scripts/build-app.sh`). Only a check build can be
    // sent to another one.
    let list = option_env!("POSTLAB_LIST_URL").filter(|url| !url.is_empty()).map(str::to_string);
    let other = std::env::var("POSTLAB_LIST_URL").ok().filter(|_| id != BUNDLE_ID);
    if let Some(url) = other.or(list) {
        config.list = Some(std::sync::Arc::new(HttpList::new(&url)));
    }
    // Connections, instead of the list. A build people get has them once they have their page.
    if let Some(url) = std::env::var("POSTLAB_CONNECT_URL").ok().filter(|_| id != BUNDLE_ID) {
        config.office = Some(std::sync::Arc::new(HttpOffice::new(&url)));
    }
    config.login = program.and_then(|program| LoginItem::new(&home, id, &program));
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
    #[cfg(target_os = "macos")]
    let _ = app.set_activation_policy(tauri::ActivationPolicy::Regular); // back in the Dock
    app.state::<App>().set_visible(true);
    if let Some(window) = app.get_webview_window("main") {
        let _ = window.show();
        let _ = window.unminimize();
        let _ = window.set_focus();
    }
}
