//! What the page can call. Everything PostLab does is an `Action`; the rest needs the system:
//! dialogs, the Finder and the clipboard. No file path or key passes through the page.

use crate::updates::Updates;
use postlab_core::action::Action;
use postlab_core::app::{App, LogName};
use postlab_core::platform;
use postlab_core::view::Part;
use tauri::{AppHandle, Manager, State, WebviewWindow};
use tauri_plugin_clipboard_manager::ClipboardExt;
use tauri_plugin_dialog::DialogExt;

type Core<'a> = State<'a, App>;

/// Everything, for a page that has just loaded. Later changes come as `part` events.
#[tauri::command(async)]
pub fn view(core: Core) -> Vec<Part> {
    core.parts()
}

#[tauri::command(async)]
pub fn act(core: Core, action: Action) -> Result<(), String> {
    core.act(action)
}

#[tauri::command(async)]
pub fn choose_dataset(core: Core, window: WebviewWindow) {
    let dialog = window.dialog().file().set_parent(&window).set_title("Choose examples to learn from");
    let chosen = dialog.add_filter("Examples (.jsonl)", &["jsonl", "json", "txt"]).blocking_pick_file();
    if let Some(file) = chosen.and_then(|file| file.into_path().ok()) {
        core.use_dataset(file);
    }
}

/// The name it was saved under, or None if the dialog was closed.
#[tauri::command(async)]
pub fn save_adapter(core: Core, window: WebviewWindow, id: String) -> Result<Option<String>, String> {
    let dialog = window.dialog().file().set_parent(&window).set_title("Save adapter");
    let chosen = dialog.set_file_name(format!("{id}-adapter")).blocking_save_file();
    let Some(target) = chosen.and_then(|file| file.into_path().ok()) else { return Ok(None) };
    core.save_adapter(&id, &target)?;
    Ok(target.file_name().map(|name| name.to_string_lossy().into_owned()))
}

#[tauri::command(async)]
pub fn show_job(core: Core, id: String) {
    if let Some(folder) = core.job_folder(&id) {
        platform::show_in_folder(&folder);
    }
}

/// The whole log of the setup, in the Finder.
#[tauri::command(async)]
pub fn show_log(core: Core) {
    if let Some(log) = core.setup_log() {
        platform::show_in_folder(&log);
    }
}

#[tauri::command(async)]
pub fn copy_code(app: AppHandle) -> Result<(), String> {
    copy_pairing_code(&app)
}

pub fn copy_pairing_code(app: &AppHandle) -> Result<(), String> {
    let code = app.state::<App>().pairing_code().ok_or("There's no code yet. Turn on sharing first.")?;
    app.clipboard().write_text(code).map_err(|e| format!("Couldn't copy the code: {e}"))
}

/// What the user's own scripts need, key included: straight to the clipboard, not through the page.
#[tauri::command(async)]
pub fn copy_script_settings(app: AppHandle) -> Result<(), String> {
    let settings = app.state::<App>().script_settings()?;
    app.clipboard().write_text(settings).map_err(|e| format!("Couldn't copy the settings: {e}"))
}

/// Although the window is open. Never during a job.
#[tauri::command(async)]
pub fn update_now(updates: State<Updates>) {
    updates.now();
}

#[tauri::command(async)]
pub fn log_tail(core: Core, name: LogName) -> String {
    core.log_tail(name)
}
