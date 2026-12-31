//! How fast each Mac trains each model, and sends to the others, measured on the user's own runs
//! (SPEC-movable-runs, SPEC-planner). It stays on this Mac.

use std::collections::BTreeMap;
use std::fs;
use std::path::PathBuf;
use std::sync::Mutex;

use serde::{Deserialize, Serialize};

use crate::sync::LockExt;
use crate::words::MODELS;

/// How much the newest step counts.
const NEWEST: f64 = 0.2;

pub struct Speeds {
    file: PathBuf,
    known: Mutex<Known>,
}

#[derive(Default, Serialize, Deserialize)]
struct Known {
    /// Tokens a second, by Mac (its endpoint ID) and model.
    #[serde(default)]
    speeds: BTreeMap<String, BTreeMap<String, f64>>,
    /// Bytes a second to other Macs, by Mac.
    #[serde(default)]
    links: BTreeMap<String, f64>,
}

impl Speeds {
    pub fn new(file: PathBuf) -> Self {
        let known = fs::read(&file).ok().and_then(|bytes| serde_json::from_slice(&bytes).ok()).unwrap_or_default();
        Self { file, known: Mutex::new(known) }
    }

    /// With a model it hasn't trained yet: as with those that it has, by their size.
    pub fn of(&self, mac: &str, base_model: &str) -> Option<f64> {
        let known = self.known.locked();
        let speeds = known.speeds.get(mac)?;
        if let Some(measured) = speeds.get(base_model) {
            return Some(*measured);
        }
        let gb = |id: &str| MODELS.iter().find(|model| model.id == id).map(|model| model.weights_gb());
        let this = gb(base_model)?;
        let likely: Vec<f64> = speeds.iter().filter_map(|(id, speed)| Some(speed * gb(id)? / this)).collect();
        (!likely.is_empty()).then(|| likely.iter().sum::<f64>() / likely.len() as f64)
    }

    pub fn link(&self, mac: &str) -> Option<f64> {
        self.known.locked().links.get(mac).copied()
    }

    /// A step there took this many seconds of computing.
    pub fn saw(&self, mac: &str, base_model: &str, tokens: f64, seconds: f64) {
        if tokens <= 0.0 || seconds <= 0.0 {
            return;
        }
        let mut known = self.known.locked();
        blend(known.speeds.entry(mac.into()).or_default(), base_model, tokens / seconds);
    }

    pub fn saw_link(&self, mac: &str, bytes_per_s: f64) {
        if bytes_per_s > 0.0 {
            blend(&mut self.known.locked().links, mac, bytes_per_s);
        }
    }

    /// Kept for the next time. Without it, Macs are judged by their memory again.
    pub fn keep(&self) {
        let known = serde_json::to_vec(&*self.known.locked()).unwrap_or_default();
        let new = self.file.with_extension("new");
        let _ = fs::write(&new, known).and_then(|()| fs::rename(&new, &self.file));
    }
}

fn blend(known: &mut BTreeMap<String, f64>, key: &str, new: f64) {
    let of = known.entry(key.into()).or_insert(new);
    *of += (new - *of) * NEWEST;
}
