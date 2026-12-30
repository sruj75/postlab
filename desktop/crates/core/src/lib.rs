//! PostLab without a window: processes, hosts, jobs, sharing (SPEC-desktop).
//!
//! Nothing here knows about Tauri. OS-specific code lives in `platform` only.

pub mod action;
pub mod app;
pub mod applog;
pub mod card;
pub mod connections;
pub mod events;
pub mod files;
pub mod gateway;
pub mod habits;
pub mod helpers;
pub mod hosts;
pub mod identity;
pub mod jobs;
pub mod keyfile;
pub mod launcher;
pub mod link;
pub mod login;
pub mod mail;
pub mod on_disk;
pub mod paths;
pub mod pick;
pub mod pirate;
pub mod platform;
pub mod power;
pub mod process;
pub mod run_page;
pub mod secrets;
pub mod selftest;
pub mod settings;
pub mod setup;
pub mod sharing;
pub mod spare;
pub mod speeds;
pub mod sync;
pub mod tryit;
pub mod update;
pub mod view;
pub mod window;
pub mod words;
