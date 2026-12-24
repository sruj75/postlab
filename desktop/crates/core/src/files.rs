//! Writing files so a crash never leaves half of one.

use std::fs;
use std::io;
use std::path::Path;

use crate::keyfile;

/// Writes next to `path` first, then moves it into place.
pub fn write_atomic(path: &Path, bytes: &[u8]) -> io::Result<()> {
    let dir = path.parent().ok_or(io::ErrorKind::InvalidInput)?;
    fs::create_dir_all(dir)?;
    let temporary = dir.join(format!(".{}", keyfile::uuid()));
    fs::write(&temporary, bytes).and_then(|()| fs::rename(&temporary, path)).inspect_err(|_| {
        let _ = fs::remove_file(&temporary);
    })
}
