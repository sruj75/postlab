//! Writing files so a crash never leaves half of one.

use std::fs;
use std::io::{self, Write};
use std::path::Path;

use crate::keyfile;
use crate::platform;

/// Writes next to `path` first, then moves it into place.
pub fn write_atomic(path: &Path, bytes: &[u8]) -> io::Result<()> {
    replace(path, |temporary| fs::write(temporary, bytes))
}

/// The same, and nobody else on this computer can read it.
pub fn write_private(path: &Path, bytes: &[u8]) -> io::Result<()> {
    replace(path, |temporary| platform::create_private_file(temporary)?.write_all(bytes))
}

fn replace(path: &Path, write: impl FnOnce(&Path) -> io::Result<()>) -> io::Result<()> {
    let dir = path.parent().ok_or(io::ErrorKind::InvalidInput)?;
    fs::create_dir_all(dir)?;
    let temporary = dir.join(format!(".{}", keyfile::uuid()));
    write(&temporary).and_then(|()| fs::rename(&temporary, path)).inspect_err(|_| {
        let _ = fs::remove_file(&temporary);
    })
}
