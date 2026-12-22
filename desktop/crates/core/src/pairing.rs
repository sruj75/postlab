//! What a renter pastes to reach a host: `postlab://pair?n=<endpoint id>&k=<key>` (SPEC-network).

use std::collections::HashSet;

#[derive(Clone, PartialEq, Eq)]
pub struct PairingCode {
    pub endpoint_id: String,
    pub key: String,
}

/// Not derived, so a key can't end up in a log by accident.
impl std::fmt::Debug for PairingCode {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        write!(f, "PairingCode({}, key hidden)", self.endpoint_id)
    }
}

/// Keys are URL-safe base64 (`keyfile::generate`), and engine session IDs use the same letters.
pub fn is_key_text(text: &str) -> bool {
    text.bytes().all(|b| b.is_ascii_alphanumeric() || b == b'-' || b == b'_')
}

impl PairingCode {
    pub fn text(&self) -> String {
        format!("postlab://pair?n={}&k={}", self.endpoint_id, self.key)
    }

    /// A pairing code, or what's wrong with it in words a renter can act on. The same rules as
    /// Python's `net/code.py`: both pass `spec/fixtures/pairing_codes.json`.
    pub fn check(text: &str) -> Result<Self, PairingProblem> {
        use PairingProblem::*;
        let text = text.trim();
        if text.is_empty() {
            return Err(Empty);
        }
        let query = text.strip_prefix("postlab://pair").ok_or(NotAPairingCode)?;
        let query = if query.is_empty() { "" } else { query.strip_prefix('?').ok_or(NotAPairingCode)? };
        if query.contains(|c: char| c.is_whitespace() || c == '#') {
            return Err(NotAPairingCode);
        }
        let fields: Vec<(&str, &str)> =
            query.split('&').filter(|f| !f.is_empty()).map(|f| f.split_once('=').unwrap_or((f, ""))).collect();
        let names: HashSet<&str> = fields.iter().map(|(name, _)| *name).collect();
        if names.len() != fields.len() || !names.iter().all(|n| ["n", "k", "h"].contains(n)) {
            return Err(NotAPairingCode);
        }
        // 0.2 codes had an address instead of an ID.
        if names.contains("h") {
            return Err(OlderPostLab);
        }
        let value = |name| fields.iter().find(|(n, _)| *n == name).map_or("", |(_, value)| value);
        let (id, key) = (value("n"), value("k"));
        if id.is_empty() {
            return Err(MissingId);
        }
        if id.len() != 64 || !id.bytes().all(|b| b.is_ascii_digit() || (b'a'..=b'f').contains(&b)) {
            return Err(BadId);
        }
        if key.is_empty() {
            return Err(MissingKey);
        }
        if key.len() < 16 || !is_key_text(key) {
            return Err(BadKey);
        }
        Ok(Self { endpoint_id: id.into(), key: key.into() })
    }
}

#[derive(Clone, Copy, Debug, PartialEq, Eq, Hash)]
pub enum PairingProblem {
    Empty,
    NotAPairingCode,
    OlderPostLab,
    MissingId,
    BadId,
    MissingKey,
    BadKey,
}

impl PairingProblem {
    pub const ALL: [Self; 7] = [
        Self::Empty,
        Self::NotAPairingCode,
        Self::OlderPostLab,
        Self::MissingId,
        Self::BadId,
        Self::MissingKey,
        Self::BadKey,
    ];

    /// The name the shared fixture uses.
    pub fn code(self) -> &'static str {
        match self {
            Self::Empty => "empty",
            Self::NotAPairingCode => "not_a_pairing_code",
            Self::OlderPostLab => "older_postlab",
            Self::MissingId => "missing_id",
            Self::BadId => "bad_id",
            Self::MissingKey => "missing_key",
            Self::BadKey => "bad_key",
        }
    }

    pub fn message(self) -> &'static str {
        match self {
            Self::Empty => "Paste the pairing code from Share this Mac on your friend's PostLab.",
            Self::NotAPairingCode => {
                "That isn't a PostLab pairing code. It starts with postlab://pair and comes from \
                 Share this Mac → Copy pairing code on your friend's PostLab."
            }
            Self::OlderPostLab => {
                "This code is from an older PostLab. Update PostLab on the other Mac, then copy a new code."
            }
            Self::MissingId | Self::MissingKey => {
                "Part of the code is missing. Copy it again from Share this Mac on your friend's PostLab."
            }
            Self::BadId | Self::BadKey => {
                "The code isn't valid: it may have been cut off. Copy it again from Share this Mac on your \
                 friend's PostLab."
            }
        }
    }
}
