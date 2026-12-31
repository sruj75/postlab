//! "Copy report": what somebody sends along when they ask for help. It's shown to them first, and PostLab never sends it.
//!
//! It has no training data, and no names, keys, links or addresses: logs can have some, so those are taken out.

use std::fs::File;
use std::io::{Read, Seek, SeekFrom};
use std::path::Path;

use crate::applog;

/// How much of each log.
const LINES: usize = 40;
const LONGEST: u64 = 32 * 1024;
/// Shorter than any key, link or ID of a Mac, longer than any word.
const KEY: usize = 32;

pub struct Part {
    pub title: String,
    pub lines: Vec<String>,
}

/// Names to take out, and what's there instead.
pub struct Names(Vec<(String, String)>);

impl Names {
    /// `others`: every Mac that PostLab knows a name of.
    pub fn new(home: &Path, this_mac: &str, others: impl IntoIterator<Item = String>) -> Self {
        let mut all = vec![(home.display().to_string(), "~".into()), (this_mac.into(), "this Mac".into())];
        if let Some(user) = home.file_name() {
            all.push((user.to_string_lossy().into(), "you".into()));
        }
        // "Mac" isn't anybody's name, and it's in half of all sentences.
        let is_name = |name: &String| !name.trim().is_empty() && name != "Mac" && name != this_mac;
        let mut others: Vec<_> = others.into_iter().filter(is_name).collect();
        others.sort();
        others.dedup();
        all.extend(others.into_iter().enumerate().map(|(i, name)| (name, format!("Mac {}", i + 1))));
        all.retain(|(name, _)| !name.trim().is_empty() && name != "Mac");
        // Some logs write "Asha\u2019s Air".
        let escaped = |(name, instead): &(String, String)| {
            let ascii: String = name
                .encode_utf16()
                .map(|c| match u8::try_from(c) {
                    Ok(c) if c.is_ascii() => char::from(c).to_string(),
                    _ => format!("\\u{c:04x}"),
                })
                .collect();
            (ascii != *name).then(|| (ascii, instead.clone()))
        };
        all.extend(all.iter().filter_map(escaped).collect::<Vec<_>>());
        all.sort_by_key(|(name, _)| std::cmp::Reverse(name.len())); // one can be a part of another
        Self(all)
    }

    fn taken_out(&self, line: &str) -> String {
        let line = self.0.iter().fold(line.to_string(), |line, (name, instead)| replace_words(&line, name, instead));
        // Any other user of this Mac.
        let mut folders = line.split("/Users/");
        let first = folders.next().unwrap_or_default().to_string();
        folders.fold(first, |line, more| format!("{line}~{}", &more[more.find('/').unwrap_or(more.len())..]))
    }
}

/// Not in the middle of a word: somebody can be called Ed.
fn replace_words(line: &str, name: &str, instead: &str) -> String {
    let (mut out, mut from) = (String::new(), 0);
    for (at, _) in line.match_indices(name) {
        let ends = at + name.len();
        let goes_on = |c: Option<char>| c.is_some_and(char::is_alphanumeric);
        if !goes_on(line[..at].chars().next_back()) && !goes_on(line[ends..].chars().next()) {
            out.push_str(&line[from..at]);
            out.push_str(instead);
            from = ends;
        }
    }
    out + &line[from..]
}

pub fn write(parts: &[Part], names: &Names) -> String {
    let part = |part: &Part| {
        let lines: Vec<_> = part.lines.iter().map(|line| format!("{}\n", clean(line, names))).collect();
        format!("## {}\n{}", part.title, if lines.is_empty() { "(nothing)\n".into() } else { lines.concat() })
    };
    parts.iter().map(part).collect::<Vec<_>>().join("\n")
}

/// The end of the newest log of that name, or nothing.
pub fn end_of_log(logs: &Path, module: &str) -> Vec<String> {
    let newest = applog::dated(logs).into_iter().filter(|log| log.module == module).max_by(|a, b| a.day.cmp(&b.day));
    newest.map_or_else(Vec::new, |log| end_of(&log.path).lines().map(last_drawn).collect())
}

/// A progress bar draws itself over and over in one line.
fn last_drawn(line: &str) -> String {
    line.trim_end_matches('\r').rsplit('\r').next().unwrap_or_default().into()
}

/// The last lines of a file.
pub fn end_of(file: &Path) -> String {
    let mut end = Vec::new();
    let read = File::open(file).and_then(|mut file| {
        let size = file.metadata()?.len();
        file.seek(SeekFrom::Start(size.saturating_sub(LONGEST)))?;
        file.read_to_end(&mut end)
    });
    let text = read.map(|_| String::from_utf8_lossy(&end)).unwrap_or_default();
    let lines: Vec<&str> = text.lines().collect();
    lines[lines.len().saturating_sub(LINES)..].join("\n")
}

fn clean(line: &str, names: &Names) -> String {
    // Pydantic quotes what it was given, and that can be somebody's data.
    let line = match (line.find("input_value="), line.rfind(", input_type=")) {
        (Some(from), Some(to)) if from < to => format!("{}input_value=…{}", &line[..from], &line[to..]),
        (Some(from), _) => format!("{}input_value=…", &line[..from]),
        _ => line.into(),
    };
    let line = names.taken_out(&line);
    let is_part = |c: char| c.is_alphanumeric() || "-_@.:+/".contains(c);
    let mut out = String::with_capacity(line.len());
    let mut rest = line.as_str();
    while let Some(start) = rest.find(is_part) {
        let word = &rest[start..];
        let word = &word[..word.find(|c| !is_part(c)).unwrap_or(word.len())];
        out.push_str(&rest[..start]);
        out.push_str(&without_secrets(word));
        rest = &rest[start + word.len()..];
    }
    out + rest
}

/// An address of a person or a Mac goes as a whole. Of a path, only what has a key in it: from there on, since a
/// link goes on with a name.
fn without_secrets(word: &str) -> String {
    let bare = word.trim_end_matches(['.', ':']);
    let end = &word[bare.len()..];
    if bare.contains('@') || bare.ends_with(".local") || bare.split('/').any(is_address) {
        return format!("…{end}");
    }
    let is_key = |piece: &str| piece.starts_with("tml-") || piece.len() >= KEY;
    let folders = bare.split('/').map(|folder| {
        let key = folder.split(['.', ':', '@']).find(|piece| is_key(piece)).and_then(|key| folder.find(key));
        key.map_or(folder.into(), |at| format!("{}…", &folder[..at]))
    });
    folders.collect::<Vec<_>>().join("/") + end
}

/// An IP address, perhaps with a port. This Mac's own `127.0.0.1` tells nobody anything.
fn is_address(word: &str) -> bool {
    let host = word.split(':').next().unwrap_or(word);
    let v4 = host.parse::<std::net::Ipv4Addr>().is_ok_and(|ip| !ip.is_loopback() && !ip.is_unspecified());
    v4 || word.parse::<std::net::Ipv6Addr>().is_ok_and(|ip| !ip.is_loopback() && !ip.is_unspecified())
}
