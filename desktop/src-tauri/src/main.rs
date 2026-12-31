#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]

mod commands;
mod icon;
mod menus;
mod notify;
mod quit;
mod updates;

use std::time::Duration;

use postlab_core::app::{App, Config};
use postlab_core::applog;
use postlab_core::login::{self, LoginItem};
use postlab_core::paths::AppPaths;
use postlab_core::platform;
use postlab_core::view::{News, Part};
use postlab_core::window::Screen;
use tauri::{AppHandle, Emitter, Manager, RunEvent, WindowEvent};
use tauri_plugin_deep_link::DeepLinkExt;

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
        .plugin(tauri_plugin_deep_link::init())
        .plugin(tauri_plugin_dialog::init())
        .plugin(tauri_plugin_clipboard_manager::init())
        .menu(menus::app_menu)
        .on_menu_event(|app, event| menus::chosen(app, &event))
        .invoke_handler(tauri::generate_handler![
            commands::view,
            commands::act,
            commands::save_adapter,
            commands::show_job,
            commands::show_log,
            commands::copy_text,
            commands::copy_invite_link,
            commands::new_invite_link,
            commands::log_tail,
            commands::answers,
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
            // Someone's link, clicked while PostLab runs, or the one that started it.
            let handle = app.handle().clone();
            app.deep_link().on_open_url(move |event| open_links(&handle, &event.urls()));
            open_links(app.handle(), &app.deep_link().get_current().ok().flatten().unwrap_or_default());
            if !background {
                look_for_invitation(app.handle().clone());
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

/// At the very first start. A link that PostLab was started by comes a moment later, and then
/// there's nothing to look for.
fn look_for_invitation(app: AppHandle) {
    std::thread::spawn(move || {
        std::thread::sleep(Duration::from_secs(2));
        if let Some(address) = app.state::<App>().first_page() {
            platform::open_page(&address);
        }
    });
}

fn open_links(app: &AppHandle, urls: &[tauri::Url]) {
    if let Some(url) = urls.last() {
        app.state::<App>().open_link(url.as_str());
        open_window(app);
    }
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
    // Only a check build can have another page behind its links.
    if let Some(page) = std::env::var("POSTLAB_LINK_PAGE").ok().filter(|_| id != BUNDLE_ID) {
        config.link_page = page;
    }
    config.login = program.and_then(|program| LoginItem::new(&home, id, &program));
    let page = app.clone();
    // Whoever was there when PostLab was opened is no news.
    let mut known: Option<Vec<String>> = None;
    // Nothing to do about an error here: the page or the menu bar is gone.
    Ok(App::new(config, move |part| {
        let _ = match part {
            Part::Menu(view) => {
                for News { id, title, text } in &view.network {
                    if known.as_ref().is_some_and(|known| !known.contains(id)) {
                        notify::show(id, title, text);
                    }
                }
                known = Some(view.network.iter().map(|news| news.id.clone()).collect());
                // Menus belong to the main thread. Waiting for it here could wait for a click there.
                let app = page.clone();
                page.run_on_main_thread(move || {
                    let _ = app.state::<menus::Status>().show(&app, view);
                })
            }
            part => {
                if matches!(&part, Part::App(view) if view.screen == Screen::Home) {
                    notify::prepare(&page);
                }
                page.emit("part", part)
            }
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
