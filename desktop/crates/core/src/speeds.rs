//! How fast each Mac trains each model, measured on the user's own runs (SPEC-movable-runs). It stays on
//! this Mac.

use std::collections::BTreeMap;
use std::fs;
use std::path::PathBuf;
use std::sync::Mutex;

use crate::sync::LockExt;

/// How much the newest step counts.
const NEWEST: f64 = 0.2;

pub struct Speeds {
    file: PathBuf,
    /// Tokens a second, by Mac (its endpoint ID) and model.
    known: Mutex<BTreeMap<String, BTreeMap<String, f64>>>,
}

impl Speeds {
    pub fn new(file: PathBuf) -> Self {
        let known = fs::read(&file).ok().and_then(|bytes| serde_json::from_slice(&bytes).ok()).unwrap_or_default();
        Self { file, known: Mutex::new(known) }
    }

    pub fn of(&self, mac: &str, base_model: &str) -> Option<f64> {
        self.known.locked().get(mac)?.get(base_model).copied()
    }

    /// A step there took this many seconds of computing.
    pub fn saw(&self, mac: &str, base_model: &str, tokens: u64, seconds: f64) {
        if tokens == 0 || seconds <= 0.0 {
            return;
        }
        let new = tokens as f64 / seconds;
        let mut known = self.known.locked();
        let of = known.entry(mac.into()).or_default().entry(base_model.into()).or_insert(new);
        *of += (new - *of) * NEWEST;
    }

    /// Kept for the next time. Without it, Macs are judged by their memory again.
    pub fn keep(&self) {
        let known = serde_json::to_vec(&*self.known.locked()).unwrap_or_default();
        let new = self.file.with_extension("new");
        let _ = fs::write(&new, known).and_then(|()| fs::rename(&new, &self.file));
    }
}
