//! Quit asks first when a job would be lost, however it's asked for: the menu bar, ⌘Q, the Dock or
//! logging out.

use std::sync::atomic::{AtomicBool, Ordering};

use postlab_core::app::App;
use tauri::{AppHandle, Manager};
use tauri_plugin_dialog::{DialogExt, MessageDialogButtons};

use crate::open_window;

/// Quits now, or asks and quits after a yes.
pub fn quit(app: &AppHandle) {
    if may_quit(app) {
        app.exit(0);
    }
}

/// False: a question is on screen, and it quits by itself after a yes.
fn may_quit(app: &AppHandle) -> bool {
    static ASKING: AtomicBool = AtomicBool::new(false);
    let Some(warning) = app.state::<App>().quit_warning() else { return true };
    if !ASKING.swap(true, Ordering::Relaxed) {
        let buttons = MessageDialogButtons::OkCancelCustom("Quit".into(), "Cancel".into());
        let mut question = app.dialog().message(warning).title("Quit PostLab?").buttons(buttons);
        // On the window, which may be closed. Without one it would be the system's, floating over
        // every other app.
        open_window(app);
        if let Some(window) = app.get_webview_window("main") {
            question = question.parent(&window);
        }
        let app = app.clone();
        question.show(move |yes| {
            ASKING.store(false, Ordering::Relaxed);
            if yes {
                app.exit(0);
            }
        });
    }
    false
}

/// ⌘Q, the Dock and logging out ask the app's delegate, but Tauri's doesn't answer
/// `applicationShouldTerminate:`. This adds it. Call it on the main thread.
#[cfg(target_os = "macos")]
pub fn ask_before_quitting(app: &AppHandle) {
    use std::ffi::{CStr, c_char, c_void};
    use std::sync::OnceLock;

    type Object = *mut c_void;

    #[link(name = "objc")]
    unsafe extern "C" {
        fn objc_getClass(name: *const c_char) -> Object;
        fn object_getClass(object: Object) -> Object;
        fn sel_registerName(name: *const c_char) -> Object;
        fn objc_msgSend();
        fn class_addMethod(class: Object, name: Object, body: *const c_void, types: *const c_char) -> i8;
    }

    static APP: OnceLock<AppHandle> = OnceLock::new();

    extern "C" fn should_terminate(_this: Object, _name: Object, _app: Object) -> usize {
        const CANCEL: usize = 0;
        const NOW: usize = 1;
        if APP.get().is_none_or(may_quit) { NOW } else { CANCEL }
    }

    /// `[object name]`, for the two messages below: no arguments, and an object back.
    ///
    /// # Safety
    /// `object` is null or a live object that has this method.
    unsafe fn send(object: Object, name: &CStr) -> Object {
        // SAFETY: objc_msgSend is called with the type of the method it finds.
        unsafe {
            let message: extern "C" fn(Object, Object) -> Object = std::mem::transmute(objc_msgSend as *const ());
            message(object, sel_registerName(name.as_ptr()))
        }
    }

    if APP.set(app.clone()).is_err() {
        return;
    }
    // SAFETY: on the main thread, where NSApplication and its delegate live. The new method takes
    // one object and returns an NSUInteger, as "Q@:@" says, and the class doesn't have it yet.
    unsafe {
        let shared = send(objc_getClass(c"NSApplication".as_ptr()), c"sharedApplication");
        let class = object_getClass(send(shared, c"delegate"));
        let name = sel_registerName(c"applicationShouldTerminate:".as_ptr());
        class_addMethod(class, name, should_terminate as *const c_void, c"Q@:@".as_ptr());
    }
}

#[cfg(not(target_os = "macos"))]
pub fn ask_before_quitting(_app: &AppHandle) {}
