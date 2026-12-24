//! Sharing's guardrails (SPEC-app-host): keep the Mac awake during a job, and know when it runs on
//! battery. The real ones are in `platform`.

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum PowerState {
    Ac,
    Battery,
}

pub trait PowerSource: Send + Sync {
    fn state(&self) -> PowerState;
    /// A MacBook: closing its lid sleeps it, whatever we ask for.
    fn has_battery(&self) -> bool;
    /// The internal battery's charge; None on a Mac without one.
    fn battery_percent(&self) -> Option<u32>;
    /// Calls `changed` on any thread each time the system reports a power change.
    fn watch(&self, changed: Box<dyn Fn() + Send + Sync>);
}

pub trait SleepBlocker: Send + Sync {
    /// Asking twice is the same as once.
    fn begin(&self);
    fn end(&self);
}
