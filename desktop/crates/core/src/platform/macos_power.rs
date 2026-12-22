//! IOKit: the power source, and the assertion that keeps the Mac awake.

use std::ffi::c_void;
use std::sync::Mutex;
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
