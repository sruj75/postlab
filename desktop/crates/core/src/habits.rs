//! When this Mac tends to be free, and for how long (SPEC-planner: What a laptop offers). All of it stays
//! here. Others only hear two numbers: how likely it's still free in an hour, and for how many hours it
//! has worked for others lately.

use std::fs;
use std::path::PathBuf;
use std::sync::Mutex;

use serde::{Deserialize, Serialize};

use crate::sync::LockExt;

const HOUR: f64 = 3600.0;
const DAY: f64 = 24.0 * HOUR;
const WEEK: f64 = 7.0 * DAY;
const WEEKS: u32 = 4;
/// Two looks further apart than this have something in between: it slept, or was off.
const GAP: f64 = 60.0;
const KEEP_EVERY: f64 = 5.0 * 60.0;
/// What's taken for likely before it's known, and how many times seen that counts for.
const USUAL: (f64, f64) = (0.8, 2.0);

pub struct Habits {
    file: PathBuf,
    known: Mutex<Known>,
}

/// From when until when, in seconds since 1970, oldest first.
type Periods = Vec<(f64, f64)>;

#[derive(Default, Serialize, Deserialize)]
struct Known {
    free: Periods,
    helped: Periods,
    #[serde(skip)]
    kept_at: f64,
}

/// What others hear of it, in steps, so that they don't hear it all the time.
#[derive(Clone, Copy, Debug, PartialEq)]
pub struct Tends {
    /// The chance that it's still free in an hour.
    pub stays: f64,
    /// Hours that it worked for others in the last 7 days.
    pub helped_h: f64,
}

impl Default for Tends {
    fn default() -> Self {
        Self { stays: USUAL.0, helped_h: 0.0 }
    }
}

impl Habits {
    pub fn new(file: PathBuf) -> Self {
        let known = fs::read(&file).ok().and_then(|bytes| serde_json::from_slice(&bytes).ok()).unwrap_or_default();
        Self { file, known: Mutex::new(known) }
    }

    /// A look, every few seconds while it's shared. `free`: others can have it, or have it now.
    pub fn saw(&self, free: bool, helps: bool, now: f64) {
        let mut guard = self.known.locked();
        let known = &mut *guard;
        for (is, periods) in [(free, &mut known.free), (helps, &mut known.helped)] {
            if is {
                match periods.last_mut().filter(|(_, until)| (0.0..=GAP).contains(&(now - *until))) {
                    Some((_, until)) => *until = now,
                    None => periods.push((now, now)),
                }
            }
            periods.retain(|(_, until)| *until > now - f64::from(WEEKS) * WEEK - DAY);
        }
        if (now - known.kept_at).abs() >= KEEP_EVERY {
            known.kept_at = now;
            let new = self.file.with_extension("new");
            let bytes = serde_json::to_vec(known).unwrap_or_default();
            let _ = fs::write(&new, bytes).and_then(|()| fs::rename(&new, &self.file));
        }
    }

    pub fn tends(&self, now: f64) -> Tends {
        let known = self.known.locked();
        let within = |at: f64| known.free.iter().find(|(from, until)| (*from..=*until).contains(&at));
        let (mut free, mut stayed) = (0.0, 0.0);
        for week in 1..=WEEKS {
            // Around this time of the week: people aren't on time to the minute.
            for about in [-0.5, 0.0, 0.5] {
                let then = now - f64::from(week) * WEEK + about * HOUR;
                if let Some((_, until)) = within(then) {
                    free += 1.0;
                    stayed += f64::from(u8::from(*until >= then + HOUR));
                }
            }
        }
        let stays = (stayed + USUAL.0 * USUAL.1) / (free + USUAL.1);
        let since = now - WEEK;
        let helped: f64 = known.helped.iter().map(|(from, until)| (until - from.max(since)).max(0.0)).sum();
        Tends { stays: (stays * 10.0).round() / 10.0, helped_h: (helped / HOUR).round() }
    }
}
