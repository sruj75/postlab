//! Whether this Mac's owner is at it, and what its apps leave free (SPEC-planner: What a laptop offers).

use std::time::{Duration, Instant};

/// Nobody touched it for this long: its owner is away.
const AWAY_AFTER: Duration = Duration::from_secs(5 * 60);
/// How often we look while it's shared.
pub const LOOK_EVERY: Duration = Duration::from_secs(2);
/// Two looks that both see somebody count, not one: a desk gets bumped.
const JUST_NOW: Duration = Duration::from_secs(3);
const SAME_TOUCH: Duration = Duration::from_millis(500);
const AGAIN_WITHIN: Duration = Duration::from_secs(8);

pub trait Spare: Send + Sync {
    /// Since somebody last touched the keyboard, the trackpad or the mouse.
    fn quiet_for(&self) -> Duration;
    /// A call, or something that fills the screen: its owner may be there without touching it.
    fn is_watched(&self) -> bool;
    /// Memory that no app needs, in GB.
    fn free_gb(&self) -> f64;
}

/// Said by one look after another.
pub struct Owner {
    here: bool,
    touched: Option<Instant>,
}

impl Default for Owner {
    fn default() -> Self {
        Self { here: true, touched: None } // until we know better
    }
}

impl Owner {
    pub fn is_here(&mut self, mac: &dyn Spare, now: Instant) -> bool {
        let quiet = mac.quiet_for();
        if self.here {
            self.here = quiet < AWAY_AFTER || mac.is_watched();
            self.touched = None;
        } else if quiet < JUST_NOW {
            let touched = now.checked_sub(quiet).unwrap_or(now);
            let since = self.touched.map(|before| touched.saturating_duration_since(before));
            self.here = since.is_some_and(|since| since > SAME_TOUCH && since <= AGAIN_WITHIN);
            if since.is_none_or(|since| since > SAME_TOUCH) {
                self.touched = Some(touched);
            }
        }
        self.here
    }
}

/// What others can have, in steps, so that they don't hear of every small change.
pub fn room_gb(free_gb: f64, cap_gb: f64, last_said: Option<f64>) -> f64 {
    const STEP: f64 = 0.5;
    let room = free_gb.min(cap_gb).max(0.0);
    let steps = (room / STEP).floor() * STEP;
    // Less is said at once, more only once it's clearly more.
    let said = last_said.filter(|said| steps > *said && room < said + 1.5 * STEP);
    if room >= cap_gb { cap_gb } else { said.unwrap_or(steps) }
}
