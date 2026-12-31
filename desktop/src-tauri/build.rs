fn main() {
    // Only these exist for the page, and each needs its line in capabilities/default.json.
    let commands = &[
        "view",
        "act",
        "save_adapter",
        "show_job",
        "show_log",
        "copy_text",
        "copy_invite_link",
        "new_invite_link",
        "log_tail",
        "answers",
        "update_now",
    ];
    let manifest = tauri_build::AppManifest::new().commands(commands);
    tauri_build::try_build(tauri_build::Attributes::new().app_manifest(manifest)).expect("tauri-build failed");
}
