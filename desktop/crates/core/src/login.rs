//! Opening at login (SPEC-auto-update): a LaunchAgent, which macOS runs when the user logs in.

use std::path::{Path, PathBuf};
use std::{fs, io};

use plist::{Dictionary, Value};

use crate::files::write_atomic;

/// Tells PostLab to start with the menu bar item only.
pub const BACKGROUND: &str = "--background";

pub struct LoginItem {
    file: PathBuf,
    bundle_id: String,
    program: PathBuf,
}

impl LoginItem {
    /// None unless the app is in an Applications folder: one opened from a disk image or Downloads
    /// won't be there at the next login.
    pub fn new(home: &Path, bundle_id: &str, program: &Path) -> Option<Self> {
        let installed = program.starts_with("/Applications") || program.starts_with(home.join("Applications"));
        installed.then(|| Self {
            file: home.join("Library/LaunchAgents").join(format!("{bundle_id}.plist")),
            bundle_id: bundle_id.into(),
            program: program.into(),
        })
    }

    pub fn is_on(&self) -> bool {
        self.file.is_file()
    }

    pub fn set(&self, on: bool) -> io::Result<()> {
        if on {
            let mut xml = Vec::new();
            self.agent().to_writer_xml(&mut xml).map_err(io::Error::other)?;
            write_atomic(&self.file, &xml)
        } else if self.is_on() {
            fs::remove_file(&self.file)
        } else {
            Ok(())
        }
    }

    fn agent(&self) -> Value {
        let program = self.program.display().to_string();
        let mut agent = Dictionary::new();
        agent.insert("Label".into(), self.bundle_id.clone().into());
        agent.insert("ProgramArguments".into(), Value::Array(vec![program.into(), BACKGROUND.into()]));
        agent.insert("RunAtLoad".into(), true.into());
        // System Settings then calls it PostLab.
        agent.insert("AssociatedBundleIdentifiers".into(), self.bundle_id.clone().into());
        // Otherwise macOS kills what's left of the group when it exits, such as an update's restart.
        agent.insert("AbandonProcessGroup".into(), true.into());
        Value::Dictionary(agent)
    }
}
