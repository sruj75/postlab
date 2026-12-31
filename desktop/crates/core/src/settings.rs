//! What PostLab remembers, in `settings.json`. Nothing secret lives here: keys are in the Keychain.

use std::fs;
use std::path::PathBuf;
use std::sync::{Arc, Mutex};

use serde::{Deserialize, Deserializer, Serialize};

use crate::files::write_atomic;
use crate::hosts::SavedHost;
use crate::sync::LockExt;

/// The pages of the one window (SPEC-app-window), named as 0.2 saved them.
#[derive(Clone, Copy, Debug, Default, PartialEq, Eq, Serialize, Deserialize)]
#[cfg_attr(test, derive(ts_rs::TS), ts(export, export_to = "core.ts"))]
#[serde(rename_all = "camelCase")]
pub enum Page {
    #[default]
    Start,
    Jobs,
    #[serde(alias = "hosts")]
    Network,
    Share,
    SelfTest,
}

#[derive(Clone, Debug, PartialEq, Serialize, Deserialize)]
#[serde(default)]
pub struct SettingsData {
    /// It was installed completely once.
    pub started: bool,
    #[serde(deserialize_with = "known_page")]
    pub page: Page,
    /// Basic or Advanced (SPEC-design). It changes what's shown, never what runs.
    pub advanced: bool,
    /// As saved; read it with `memory_cap_percent()`, which keeps it in range.
    pub memory_cap_percent: u32,
    pub only_on_power: bool,
    /// Sharing is left on: it starts again with PostLab.
    pub sharing: bool,
    /// The page behind the links was opened once, for the invitation somebody came here by.
    pub looked_for_invitation: bool,
    /// Opening at login was turned on once. After that it's the user's to change.
    pub login_offered: bool,
    pub lid_notice_shown: bool,
    pub hosts: Vec<SavedHost>,
}

/// A page this version doesn't have opens Start, and the other settings stay as they are.
fn known_page<'de, D: Deserializer<'de>>(saved: D) -> Result<Page, D::Error> {
    Ok(serde_json::from_value(serde_json::Value::deserialize(saved)?).unwrap_or_default())
}

impl Default for SettingsData {
    fn default() -> Self {
        Self {
            started: false,
            page: Page::default(),
            advanced: false,
            memory_cap_percent: 75,
            only_on_power: true,
            sharing: true, // until somebody is connected, that lets nobody in
            looked_for_invitation: false,
            login_offered: false,
            lid_notice_shown: false,
            hosts: Vec::new(),
        }
    }
}

impl SettingsData {
    /// How much of this Mac's memory a friend's job may use: 25 to 90 percent.
    pub fn memory_cap_percent(&self) -> u32 {
        self.memory_cap_percent.clamp(25, 90)
    }

    pub fn set_memory_cap_percent(&mut self, percent: u32) {
        self.memory_cap_percent = percent.clamp(25, 90);
    }
}

/// Shared by the models. Every change is saved at once.
#[derive(Clone)]
pub struct Settings(Arc<Inner>);

struct Inner {
    path: Option<PathBuf>,
    data: Mutex<SettingsData>,
}

impl Settings {
    /// Reads `path`. A file that can't be read is kept beside the new one rather than overwritten:
    /// it knows the limits this Mac was given, and that sharing was turned off, for example.
    pub fn open(path: PathBuf) -> Self {
        let read = fs::read(&path).ok();
        let saved = read.as_deref().map(serde_json::from_slice::<SettingsData>);
        let first = saved.is_none();
        let broken = matches!(saved, Some(Err(_)));
        if broken {
            let _ = fs::rename(&path, path.with_extension("json.broken"));
        }
        let mut data = saved.and_then(Result::ok).unwrap_or_default();
        if broken {
            (data.started, data.sharing, data.looked_for_invitation) = (true, false, true);
        }
        let settings = Self(Arc::new(Inner { path: Some(path), data: Mutex::new(data) }));
        if first {
            settings.update(|_| {});
        }
        settings
    }

    /// Kept in memory only. For tests.
    pub fn in_memory(data: SettingsData) -> Self {
        Self(Arc::new(Inner { path: None, data: Mutex::new(data) }))
    }

    pub fn get(&self) -> SettingsData {
        self.0.data.locked().clone()
    }

    pub fn update<T>(&self, change: impl FnOnce(&mut SettingsData) -> T) -> T {
        let mut data = self.0.data.locked();
        let result = change(&mut data);
        if let Some(path) = &self.0.path
            && let Ok(json) = serde_json::to_vec_pretty(&*data)
            && let Err(e) = write_atomic(path, &json)
        {
            crate::applog::note(&format!("couldn't save {}: {e}", path.display()));
        }
        result
    }
}
