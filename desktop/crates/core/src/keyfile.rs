//! Keys handed to child processes through a `0600` file, never in arguments or the environment
//! (SPEC-app-shell). Put the file in `Command::delete_after_exit`, so it goes when the child does.

use std::fs;
use std::io::{self, Write};
use std::path::{Path, PathBuf};

use crate::platform;

/// 32 random bytes as URL-safe base64.
pub fn generate() -> String {
    const LETTERS: &[u8; 64] = b"ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-_";
    let bytes: [u8; 32] = random();
    let mut key = String::with_capacity(43);
    for chunk in bytes.chunks(3) {
        let bits = chunk.iter().fold(0u32, |all, b| all << 8 | u32::from(*b)) << (8 * (3 - chunk.len()));
        for i in 0..=chunk.len() {
            key.push(LETTERS[(bits >> (18 - 6 * i) & 63) as usize] as char);
        }
    }
    key
}

/// A random UUID, upper case like the ones 0.2 saved.
pub fn uuid() -> String {
    let mut b: [u8; 16] = random();
    b[6] = b[6] & 0x0f | 0x40;
    b[8] = b[8] & 0x3f | 0x80;
    let hex: String = b.iter().map(|x| format!("{x:02X}")).collect();
    [&hex[..8], &hex[8..12], &hex[12..16], &hex[16..20], &hex[20..]].join("-")
}

pub(crate) fn random<const N: usize>() -> [u8; N] {
    let mut bytes = [0; N];
    getrandom::fill(&mut bytes).expect("the system has no randomness");
    bytes
}

/// Writes `key` to a new file in `dir` (made `0700`). The file is `0600` from the moment it
/// exists, so nobody else can ever read it.
pub fn write(key: &str, dir: &Path) -> io::Result<PathBuf> {
    platform::create_private_dir(dir)?;
    let path = dir.join(format!("{}.key", uuid()));
    let mut file = platform::create_private_file(&path)?;
    if let Err(e) = file.write_all(key.as_bytes()) {
        let _ = fs::remove_file(&path);
        return Err(e);
    }
    Ok(path)
}

/// At launch: removes key files left behind by a crash. Children read theirs once, as they start,
/// so this never pulls a key from under a running one.
pub fn sweep(dir: &Path) {
    let Ok(entries) = fs::read_dir(dir) else { return };
    for entry in entries.flatten() {
        let path = entry.path();
        if path.extension().is_some_and(|e| e == "key") {
            let _ = fs::remove_file(path);
        }
    }
}
