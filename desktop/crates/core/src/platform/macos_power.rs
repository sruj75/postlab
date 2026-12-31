//! IOKit: the power source, and the assertion that keeps the Mac awake.

use std::ffi::c_void;
use std::sync::{Mutex, OnceLock, mpsc};
use std::thread;

use core_foundation::array::{CFArray, CFArrayRef};
use core_foundation::base::{CFType, CFTypeRef, TCFType};
use core_foundation::dictionary::{CFDictionary, CFDictionaryRef};
use core_foundation::number::CFNumber;
use core_foundation::runloop::{CFRunLoop, CFRunLoopSource, CFRunLoopSourceRef, kCFRunLoopDefaultMode};
use core_foundation::string::{CFString, CFStringRef};

use crate::power::{PowerSource, PowerState, SleepBlocker};
use crate::sync::LockExt;

#[link(name = "IOKit", kind = "framework")]
unsafe extern "C" {
    fn IOPSCopyPowerSourcesInfo() -> CFTypeRef;
    fn IOPSCopyPowerSourcesList(info: CFTypeRef) -> CFArrayRef;
    fn IOPSGetPowerSourceDescription(info: CFTypeRef, source: CFTypeRef) -> CFDictionaryRef;
    fn IOPSGetProvidingPowerSourceType(info: CFTypeRef) -> CFStringRef;
    fn IOPSNotificationCreateRunLoopSource(
        callback: extern "C" fn(*mut c_void),
        context: *mut c_void,
    ) -> CFRunLoopSourceRef;
    fn IOPMAssertionCreateWithName(kind: CFStringRef, level: u32, name: CFStringRef, id: *mut u32) -> i32;
    fn IOPMAssertionRelease(id: u32) -> i32;
    fn IORegisterForSystemPower(
        context: *mut c_void,
        port: *mut *mut c_void,
        callback: extern "C" fn(*mut c_void, u32, u32, *mut c_void),
        notifier: *mut u32,
    ) -> u32;
    fn IONotificationPortGetRunLoopSource(port: *mut c_void) -> CFRunLoopSourceRef;
    fn IOAllowPowerChange(root: u32, change: isize) -> i32;
}

/// From `IOPSGetProvidingPowerSourceType`: "AC Power", "Battery Power" or "Off Line".
/// No information at all means a desktop Mac, which is always on power.
pub fn power_state(providing: Option<&str>) -> PowerState {
    if providing == Some("Battery Power") { PowerState::Battery } else { PowerState::Ac }
}

/// Current Capacity of Max Capacity (100 on Apple silicon).
pub fn charge_percent(now: Option<i64>, full: Option<i64>) -> Option<u32> {
    let (now, full) = (now?, full.filter(|f| *f > 0)?);
    Some((now.max(0) as f64 * 100.0 / full as f64).round() as u32)
}

/// This Mac's own power source.
pub struct SystemPower;

fn power_info() -> Option<CFType> {
    // SAFETY: a Copy function: we own what it returns, unless it's null.
    unsafe {
        let info = IOPSCopyPowerSourcesInfo();
        (!info.is_null()).then(|| CFType::wrap_under_create_rule(info))
    }
}

fn internal_battery() -> Option<CFDictionary<CFString, CFType>> {
    let info = power_info()?;
    // SAFETY: the list is a Copy (ours); each description is a Get (retained by the wrapper).
    unsafe {
        let list = IOPSCopyPowerSourcesList(info.as_CFTypeRef());
        if list.is_null() {
            return None;
        }
        let list: CFArray<CFType> = CFArray::wrap_under_create_rule(list);
        list.iter().find_map(|source| {
            let description = IOPSGetPowerSourceDescription(info.as_CFTypeRef(), source.as_CFTypeRef());
            if description.is_null() {
                return None;
            }
            let battery: CFDictionary<CFString, CFType> = CFDictionary::wrap_under_get_rule(description);
            let kind = battery.find(CFString::from_static_string("Type"))?.downcast::<CFString>()?;
            (kind == "InternalBattery").then_some(battery)
        })
    }
}

impl PowerSource for SystemPower {
    fn state(&self) -> PowerState {
        let kind = power_info().and_then(|info| {
            // SAFETY: a Get function: the wrapper retains it, unless it's null.
            unsafe {
                let kind = IOPSGetProvidingPowerSourceType(info.as_CFTypeRef());
                (!kind.is_null()).then(|| CFString::wrap_under_get_rule(kind).to_string())
            }
        });
        power_state(kind.as_deref())
    }

    fn has_battery(&self) -> bool {
        internal_battery().is_some()
    }

    fn battery_percent(&self) -> Option<u32> {
        let battery = internal_battery()?;
        let number = |key| battery.find(CFString::from_static_string(key))?.downcast::<CFNumber>()?.to_i64();
        charge_percent(number("Current Capacity"), number("Max Capacity"))
    }

    /// On a thread of its own, for as long as the app runs.
    fn watch(&self, changed: Box<dyn Fn() + Send + Sync>) {
        type Handler = Box<dyn Fn() + Send + Sync>;
        extern "C" fn notify(context: *mut c_void) {
            // SAFETY: the leaked handler below.
            unsafe { (*context.cast::<Handler>())() }
        }
        thread::spawn(move || {
            let context = Box::into_raw(Box::new(changed));
            // SAFETY: the handler is never freed, so the callback can't outlive it.
            unsafe {
                let source = IOPSNotificationCreateRunLoopSource(notify, context.cast());
                if source.is_null() {
                    return;
                }
                let source = CFRunLoopSource::wrap_under_create_rule(source);
                CFRunLoop::get_current().add_source(&source, kCFRunLoopDefaultMode);
            }
            CFRunLoop::run_current();
        });
    }

    fn watch_sleep(&self, told: Box<dyn Fn(bool) + Send + Sync>) {
        watch_sleep(told);
    }
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum SleepNews {
    /// Nobody has used it for a while: may it sleep?
    MayIt,
    /// It does, as soon as we've answered, or after 30 seconds.
    Sleeps,
    Awake,
}

/// From IOKit/IOMessage.h. Of the others none is for us.
pub fn sleep_news(message: u32) -> Option<SleepNews> {
    match message {
        0xE000_0270 => Some(SleepNews::MayIt),
        0xE000_0280 => Some(SleepNews::Sleeps),
        0xE000_0300 => Some(SleepNews::Awake),
        _ => None,
    }
}

/// On a thread of its own, for as long as the app runs. False if the system won't tell us.
pub fn watch_sleep(told: Box<dyn Fn(bool) + Send + Sync>) -> bool {
    struct Watcher {
        told: Box<dyn Fn(bool) + Send + Sync>,
        root: OnceLock<u32>,
    }
    extern "C" fn notify(context: *mut c_void, _: u32, message: u32, change: *mut c_void) {
        // SAFETY: the leaked watcher below.
        let watcher = unsafe { &*context.cast::<Watcher>() };
        match sleep_news(message) {
            Some(SleepNews::Awake) => return (watcher.told)(false),
            Some(SleepNews::Sleeps) => (watcher.told)(true),
            Some(SleepNews::MayIt) => {} // whoever minds holds an assertion
            None => return,
        }
        if let Some(root) = watcher.root.get() {
            // SAFETY: the connection these messages come from, and the number that came with this one.
            unsafe { IOAllowPowerChange(*root, change as isize) };
        }
    }
    let (say, taken_on) = mpsc::channel();
    thread::spawn(move || {
        let watcher: &'static Watcher = Box::leak(Box::new(Watcher { told, root: OnceLock::new() }));
        let (mut port, mut notifier) = (std::ptr::null_mut(), 0);
        // SAFETY: the watcher is never freed. Messages only come once the loop below runs, on this
        // thread, so `root` is set by then. The port, and so its source, is never destroyed.
        unsafe {
            let context = std::ptr::from_ref(watcher).cast_mut().cast();
            let root = IORegisterForSystemPower(context, &mut port, notify, &mut notifier);
            let _ = say.send(root != 0);
            if root == 0 {
                return;
            }
            let _ = watcher.root.set(root);
            let source = CFRunLoopSource::wrap_under_get_rule(IONotificationPortGetRunLoopSource(port));
            CFRunLoop::get_current().add_source(&source, kCFRunLoopDefaultMode);
        }
        CFRunLoop::run_current();
    });
    taken_on.recv().unwrap_or(false)
}

/// Keeps the Mac from sleeping when nobody uses it. `pmset -g assertions` shows it by its name.
pub struct SystemSleep {
    name: String,
    assertion: Mutex<Option<u32>>,
}

impl SystemSleep {
    pub fn new(name: &str) -> Self {
        Self { name: name.into(), assertion: Mutex::new(None) }
    }
}

impl SleepBlocker for SystemSleep {
    fn begin(&self) {
        const ON: u32 = 255;
        let mut assertion = self.assertion.locked();
        if assertion.is_some() {
            return;
        }
        let kind = CFString::from_static_string("PreventUserIdleSystemSleep");
        let name = CFString::new(&self.name);
        let mut id = 0;
        // SAFETY: both strings live until the call returns, and `id` is ours.
        let result =
            unsafe { IOPMAssertionCreateWithName(kind.as_concrete_TypeRef(), ON, name.as_concrete_TypeRef(), &mut id) };
        if result == 0 {
            *assertion = Some(id);
        }
    }

    fn end(&self) {
        if let Some(id) = self.assertion.locked().take() {
            // SAFETY: an assertion we made and haven't released.
            unsafe { IOPMAssertionRelease(id) };
        }
    }
}

impl Drop for SystemSleep {
    fn drop(&mut self) {
        self.end();
    }
}
