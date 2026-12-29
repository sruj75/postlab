//! "Rahul wants to connect", from macOS while the window is closed or behind others. Tauri's plugin
//! for this uses the old kind, which Apple gave up in macOS 11.

use tauri::AppHandle;

/// Asks the user, once, whether PostLab may. Their click on a notification opens Connections.
pub fn prepare(app: &AppHandle) {
    #[cfg(target_os = "macos")]
    mac::prepare(app);
    #[cfg(not(target_os = "macos"))]
    let _ = app;
}

pub fn wants_to_connect(person: &str, name: &str) {
    #[cfg(target_os = "macos")]
    mac::show(
        person,
        &format!("{name} wants to connect"),
        "You could then use each other's Macs while they're idle. Accept or decline in PostLab.",
    );
    #[cfg(not(target_os = "macos"))]
    let _ = (person, name);
}

#[cfg(target_os = "macos")]
mod mac {
    use std::sync::OnceLock;

    use block2::{DynBlock, RcBlock};
    use objc2::rc::Retained;
    use objc2::runtime::{Bool, NSObject, NSObjectProtocol, ProtocolObject};
    use objc2::{AnyThread, DefinedClass, define_class, msg_send};
    use objc2_foundation::{NSError, NSString};
    use objc2_user_notifications::*;
    use postlab_core::applog;
    use postlab_core::settings::Page;
    use tauri::AppHandle;

    use crate::menus;

    define_class!(
        // SAFETY: NSObject has no rules for its subclasses, and there's no Drop.
        #[unsafe(super(NSObject))]
        #[name = "PostLabNotifications"]
        #[ivars = AppHandle]
        struct Delegate;

        unsafe impl NSObjectProtocol for Delegate {}

        unsafe impl UNUserNotificationCenterDelegate for Delegate {
            /// Also while PostLab is in front: the window may be on another page.
            #[unsafe(method(userNotificationCenter:willPresentNotification:withCompletionHandler:))]
            fn will_present(
                &self,
                _: &UNUserNotificationCenter,
                _: &UNNotification,
                show: &DynBlock<dyn Fn(UNNotificationPresentationOptions)>,
            ) {
                show.call((UNNotificationPresentationOptions::Banner | UNNotificationPresentationOptions::List,));
            }

            #[unsafe(method(userNotificationCenter:didReceiveNotificationResponse:withCompletionHandler:))]
            fn clicked(&self, _: &UNUserNotificationCenter, _: &UNNotificationResponse, done: &DynBlock<dyn Fn()>) {
                let app = self.ivars().clone();
                let _ = self.ivars().run_on_main_thread(move || menus::show(&app, Page::Connections));
                done.call(());
            }
        }
    );

    struct Kept(#[expect(dead_code, reason = "the center only borrows it")] Retained<Delegate>);
    // SAFETY: it's kept alive here and never used again; AppHandle may be used from any thread.
    unsafe impl Send for Kept {}
    unsafe impl Sync for Kept {}

    static DELEGATE: OnceLock<Kept> = OnceLock::new();

    pub fn prepare(app: &AppHandle) {
        // A bare program, as `cargo run` makes, has no notifications, and asking for them ends it.
        if !std::env::current_exe().is_ok_and(|exe| exe.to_string_lossy().contains(".app/Contents/MacOS/")) {
            return;
        }
        DELEGATE.get_or_init(|| {
            let delegate = Delegate::alloc().set_ivars(app.clone());
            // SAFETY: NSObject's init has this signature.
            let delegate: Retained<Delegate> = unsafe { msg_send![super(delegate), init] };
            let center = UNUserNotificationCenter::currentNotificationCenter();
            center.setDelegate(Some(ProtocolObject::from_ref(&*delegate)));
            let answered = RcBlock::new(|allowed: Bool, _: *mut NSError| {
                applog::note(&format!("notifications allowed: {}", allowed.as_bool()));
            });
            center.requestAuthorizationWithOptions_completionHandler(UNAuthorizationOptions::Alert, &answered);
            Kept(delegate)
        });
    }

    /// A newer one with the same `id` takes its place.
    pub fn show(id: &str, title: &str, text: &str) {
        if DELEGATE.get().is_none() {
            return;
        }
        let content = UNMutableNotificationContent::new();
        content.setTitle(&NSString::from_str(title));
        content.setBody(&NSString::from_str(text));
        let request =
            UNNotificationRequest::requestWithIdentifier_content_trigger(&NSString::from_str(id), &content, None);
        UNUserNotificationCenter::currentNotificationCenter()
            .addNotificationRequest_withCompletionHandler(&request, None);
    }
}
