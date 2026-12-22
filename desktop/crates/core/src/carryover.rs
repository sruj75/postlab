//! The first launch after the Swift app: settings and paired hosts, read once from its
//! preferences. They're left as they are, so going back works. Keys stay in the Keychain.

use std::path::Path;

use plist::{Dictionary, Value};
use serde::Deserialize;

use crate::hosts::SavedHost;
use crate::settings::{Page, SettingsData};

/// 2001-01-01, where Apple counts seconds from.
const APPLE_EPOCH: f64 = 978_307_200.0;

/// What the preferences file says; what it doesn't is as in a new install.
pub fn read(preferences: &Path) -> SettingsData {
    Value::from_file(preferences).ok().and_then(Value::into_dictionary).map(|old| convert(&old)).unwrap_or_default()
}

fn convert(old: &Dictionary) -> SettingsData {
    let new = SettingsData::default();
    let flag = |key| old.get(key).and_then(Value::as_boolean);
    let text = |key| old.get(key).and_then(Value::as_string);
    let mode = text("mode"); // before 0.2.0 a Mac chose a mode instead: "host" or "rent"
    let page = text("section").and_then(|page| serde_json::from_value(page.into()).ok());
    let mut settings = SettingsData {
        started: flag("started").unwrap_or(false) || mode.is_some(),
        page: page.unwrap_or(if mode == Some("host") { Page::Share } else { Page::Hosts }),
        only_on_power: flag("host.onlyOnPower").unwrap_or(new.only_on_power),
        lid_notice_shown: flag("host.lidNoticeShown").unwrap_or(false),
        hosts: old.get("rent.hosts").and_then(Value::as_data).map(hosts).unwrap_or_default(),
        ..new
    };
    if let Some(percent) = old.get("host.memoryCapPercent").and_then(Value::as_signed_integer) {
        settings.set_memory_cap_percent(percent.clamp(0, 100) as u32);
    }
    settings
}

#[derive(Deserialize)]
#[serde(rename_all = "camelCase")]
struct OldHost {
    id: String,
    #[serde(rename = "endpointID")]
    endpoint_id: Option<String>,
    name: Option<String>,
    added_at: f64,
    host: Option<String>,
    port: Option<u16>,
}

/// One host that can't be read doesn't lose the others.
fn hosts(json: &[u8]) -> Vec<SavedHost> {
    let all: Vec<serde_json::Value> = serde_json::from_slice(json).unwrap_or_default();
    let read = all.into_iter().filter_map(|host| serde_json::from_value::<OldHost>(host).ok());
    read.map(|old| SavedHost {
        id: old.id,
        old_address: old.host.filter(|_| old.endpoint_id.is_none()).map(|host| match old.port {
            Some(port) => format!("{host}:{port}"),
            None => host,
        }),
        endpoint_id: old.endpoint_id,
        name: old.name,
        added_at: old.added_at + APPLE_EPOCH,
    })
    .collect()
}
