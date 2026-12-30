//! Whether somebody is at this Mac, and how much memory is free. None of this needs a permission.

use std::mem::MaybeUninit;
use std::sync::OnceLock;
use std::time::Duration;

use core_foundation::array::{CFArray, CFArrayRef};
use core_foundation::base::{CFType, TCFType};
use core_foundation::dictionary::CFDictionary;
use core_foundation::number::CFNumber;
use core_foundation::string::CFString;

use crate::spare::Spare;

#[repr(C)]
#[derive(Clone, Copy, Debug, Default, PartialEq)]
pub struct Rect {
    pub x: f64,
    pub y: f64,
    pub width: f64,
    pub height: f64,
}

#[link(name = "CoreGraphics", kind = "framework")]
unsafe extern "C" {
    fn CGEventSourceSecondsSinceLastEventType(state: i32, kind: u32) -> f64;
    fn CGMainDisplayID() -> u32;
    fn CGDisplayIsAsleep(display: u32) -> u32;
    fn CGDisplayBounds(display: u32) -> Rect;
    fn CGGetActiveDisplayList(most: u32, displays: *mut u32, count: *mut u32) -> i32;
    fn CGWindowListCopyWindowInfo(option: u32, relative_to: u32) -> CFArrayRef;
}

#[repr(C)]
struct AudioAddress {
    selector: u32,
    scope: u32,
    element: u32,
}

#[link(name = "CoreAudio", kind = "framework")]
unsafe extern "C" {
    fn AudioObjectGetPropertyData(
        object: u32,
        address: *const AudioAddress,
        qualifier_size: u32,
        qualifier: *const std::ffi::c_void,
        size: *mut u32,
        data: *mut std::ffi::c_void,
    ) -> i32;
}

/// This Mac's own desk.
pub struct SystemSpare;

impl Spare for SystemSpare {
    fn quiet_for(&self) -> Duration {
        /// What the hardware did, not what programs pretend.
        const HARDWARE: i32 = 1;
        const ANYTHING: u32 = u32::MAX;
        // SAFETY: takes and gives plain numbers.
        let seconds = unsafe { CGEventSourceSecondsSinceLastEventType(HARDWARE, ANYTHING) };
        Duration::try_from_secs_f64(seconds).unwrap_or_default()
    }

    fn is_watched(&self) -> bool {
        // SAFETY: takes and gives plain numbers.
        let dark = unsafe { CGDisplayIsAsleep(CGMainDisplayID()) } != 0;
        listens() || (!dark && fills_a_screen(&windows(), &screens()))
    }

    fn free_gb(&self) -> f64 {
        free_gb().unwrap_or_default()
    }
}

/// A program records from the microphone, as in a call.
fn listens() -> bool {
    const SYSTEM: u32 = 1;
    let ask = |object, selector: &[u8; 4]| {
        let address =
            AudioAddress { selector: u32::from_be_bytes(*selector), scope: u32::from_be_bytes(*b"glob"), element: 0 };
        let (mut value, mut size) = (0u32, size_of::<u32>() as u32);
        // SAFETY: both properties are one u32, and `size` says that's the room there is.
        let result = unsafe {
            AudioObjectGetPropertyData(object, &address, 0, std::ptr::null(), &mut size, (&raw mut value).cast())
        };
        (result == 0).then_some(value)
    };
    let microphone = ask(SYSTEM, b"dIn ").filter(|device| *device != 0);
    microphone.and_then(|device| ask(device, b"gone")).is_some_and(|running| running != 0)
}

fn screens() -> Vec<Rect> {
    let (mut ids, mut count) = ([0u32; 16], 0);
    // SAFETY: there's room for as many as we say.
    unsafe {
        CGGetActiveDisplayList(ids.len() as u32, ids.as_mut_ptr(), &mut count);
        ids.iter().take(count as usize).map(|id| CGDisplayBounds(*id)).collect()
    }
}

/// Every window that can be seen: its level, and where it is. Not whose it is or what's in it.
fn windows() -> Vec<(i64, Rect)> {
    const ON_SCREEN: u32 = 1;
    const NOT_THE_DESKTOP: u32 = 1 << 4;
    // SAFETY: a Copy function: we own what it returns, unless it's null.
    let list: CFArray<CFType> = unsafe {
        let list = CGWindowListCopyWindowInfo(ON_SCREEN | NOT_THE_DESKTOP, 0);
        if list.is_null() {
            return Vec::new();
        }
        CFArray::wrap_under_create_rule(list)
    };
    let about = |window: &CFType| {
        type Named = CFDictionary<CFString, CFType>;
        // SAFETY: every element is a dictionary with strings as keys, and so are its bounds.
        let named = |it: &CFType| unsafe { Named::wrap_under_get_rule(it.as_CFTypeRef().cast()) };
        let window = named(window);
        let bounds = named(&*window.find(CFString::from_static_string("kCGWindowBounds"))?);
        let level = window.find(CFString::from_static_string("kCGWindowLayer"))?.downcast::<CFNumber>()?.to_i64()?;
        let side = |name| bounds.find(CFString::from_static_string(name))?.downcast::<CFNumber>()?.to_f64();
        Some((level, Rect { x: side("X")?, y: side("Y")?, width: side("Width")?, height: side("Height")? }))
    };
    list.iter().filter_map(|window| about(&window)).collect()
}

/// A film, a game or a talk: a window as wide as the screen, without the menu bar above it.
pub fn fills_a_screen(windows: &[(i64, Rect)], screens: &[Rect]) -> bool {
    const APPS: i64 = 0;
    const MENU_BAR: i64 = 24;
    screens.iter().any(|screen| {
        let on_it = |r: &Rect| {
            (r.x >= screen.x - 1.0 && r.x < screen.x + screen.width)
                && (r.y >= screen.y - 1.0 && r.y < screen.y + screen.height)
        };
        let fills = |r: &Rect| on_it(r) && r.width >= screen.width && r.height >= 0.9 * screen.height;
        windows.iter().any(|(level, r)| *level == APPS && fills(r))
            && !windows.iter().any(|(level, r)| *level == MENU_BAR && on_it(r))
    })
}

/// What Activity Monitor calls used is what apps and the system need. The rest is files that can be
/// read again.
fn free_gb() -> Option<f64> {
    static HOST: OnceLock<libc::mach_port_t> = OnceLock::new();
    #[allow(deprecated)] // the crate that it points to is for this alone
    // SAFETY: takes nothing, and gives a number.
    let host = *HOST.get_or_init(|| unsafe { libc::mach_host_self() });
    let mut now = MaybeUninit::<libc::vm_statistics64>::zeroed();
    let mut count = libc::HOST_VM_INFO64_COUNT;
    // SAFETY: `count` says how much room there is in `now`, and all zeros are fine in it.
    let (now, page) = unsafe {
        let result = libc::host_statistics64(host, libc::HOST_VM_INFO64, now.as_mut_ptr().cast(), &mut count);
        if result != libc::KERN_SUCCESS {
            return None;
        }
        (now.assume_init(), libc::sysconf(libc::_SC_PAGESIZE) as f64)
    };
    let apps = now.internal_page_count.saturating_sub(now.purgeable_count);
    let used = f64::from(apps) + f64::from(now.wire_count) + f64::from(now.compressor_page_count);
    Some((super::memory_gb() - used * page / 1_073_741_824.0).max(0.0))
}
