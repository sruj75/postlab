fn main() {
    println!("cargo:rerun-if-env-changed=POSTLAB_LIST_URL");
    // Only these exist for the page, and each needs its line in capabilities/default.json.
    let commands = &[
        "view",
        "act",
        "choose_dataset",
        "save_adapter",
        "show_job",
        "show_log",
        "copy_code",
        "copy_text",
        "log_tail",
        "update_now",
    ];
    let manifest = tauri_build::AppManifest::new().commands(commands);
    tauri_build::try_build(tauri_build::Attributes::new().app_manifest(manifest)).expect("tauri-build failed");
}
