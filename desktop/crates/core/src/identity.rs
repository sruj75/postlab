//! IDs that prove themselves (SPEC-connections: How it's built). A person has one and each Mac has
//! two; an ID is the public half of a key, and iroh knows Macs by the same ones. It's enough to
//! check what its owner signed, and to seal something that only its owner can open.

use std::fmt;
use std::str::FromStr;

use base64::Engine;
use base64::engine::general_purpose::URL_SAFE_NO_PAD as BASE64;
use crypto_box::aead::OsRng;
use crypto_box::{PublicKey, SecretKey};
use ed25519_dalek::{Signature, Signer, SigningKey, VerifyingKey};
use serde::{Deserialize, Serialize};

use crate::secrets::{SecretError, Secrets, load_or_create};

/// Written as 64 hex digits, as iroh does.
#[derive(Clone, Copy, PartialEq, Eq, Hash, PartialOrd, Ord, Serialize, Deserialize)]
#[serde(try_from = "String", into = "String")]
pub struct Id([u8; 32]);

impl Id {
    pub fn bytes(&self) -> &[u8; 32] {
        &self.0
    }

    pub fn seal(&self, bytes: &[u8]) -> Vec<u8> {
        // Checked when this ID was made, and sealing can't fail with a good one.
        let to = VerifyingKey::from_bytes(&self.0).expect("a checked ID").to_montgomery();
        PublicKey::from(to.to_bytes()).seal(&mut OsRng, bytes).expect("sealing")
    }
}

impl TryFrom<[u8; 32]> for Id {
    type Error = &'static str;

    fn try_from(bytes: [u8; 32]) -> Result<Self, Self::Error> {
        match VerifyingKey::from_bytes(&bytes) {
            Ok(key) if !key.is_weak() => Ok(Self(bytes)),
            _ => Err("not an ID"),
        }
    }
}

impl FromStr for Id {
    type Err = &'static str;

    fn from_str(text: &str) -> Result<Self, Self::Err> {
        let mut bytes = [0; 32];
        if text.len() != 64 || !text.bytes().all(|b| matches!(b, b'0'..=b'9' | b'a'..=b'f')) {
            return Err("not an ID");
        }
        for (byte, pair) in bytes.iter_mut().zip(text.as_bytes().chunks(2)) {
            let digit = |b: u8| (b as char).to_digit(16).unwrap_or(0) as u8;
            *byte = digit(pair[0]) << 4 | digit(pair[1]);
        }
        bytes.try_into()
    }
}

impl TryFrom<String> for Id {
    type Error = &'static str;

    fn try_from(text: String) -> Result<Self, Self::Error> {
        text.parse()
    }
}

impl From<Id> for String {
    fn from(id: Id) -> Self {
        id.to_string()
    }
}

impl fmt::Display for Id {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        self.0.iter().try_for_each(|byte| write!(f, "{byte:02x}"))
    }
}

impl fmt::Debug for Id {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        fmt::Display::fmt(self, f)
    }
}

/// A text with its writer's signature. `purpose` keeps one kind of text from passing as another.
#[derive(Clone, Debug, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Signed {
    pub text: String,
    pub signature: String,
}

impl Signed {
    pub fn is_by(&self, writer: &Id, purpose: &str) -> bool {
        let signature = BASE64.decode(&self.signature).ok().and_then(|bytes| Signature::from_slice(&bytes).ok());
        let (Some(signature), Ok(key)) = (signature, VerifyingKey::from_bytes(&writer.0)) else { return false };
        key.verify_strict(&signed_bytes(purpose, &self.text), &signature).is_ok()
    }
}

fn signed_bytes(purpose: &str, text: &str) -> Vec<u8> {
    format!("PostLab {purpose} 1\n{text}").into_bytes()
}

/// The secret half. It's in the Keychain, and nowhere else.
pub struct Key(SigningKey);

impl Key {
    /// The one kept for `account`; the first time, a new one.
    pub fn kept(keys: &dyn Secrets, account: &str) -> Result<Self, SecretError> {
        Self::of(&load_or_create(keys, account)?).ok_or_else(|| SecretError(format!("{account} is damaged")))
    }

    /// From 32 bytes in URL-safe base64, as `keyfile::generate` makes them and iroh gets them.
    pub fn of(secret: &str) -> Option<Self> {
        let bytes: [u8; 32] = BASE64.decode(secret).ok()?.try_into().ok()?;
        Some(Self(SigningKey::from_bytes(&bytes)))
    }

    pub fn id(&self) -> Id {
        Id(self.0.verifying_key().to_bytes())
    }

    pub fn sign(&self, purpose: &str, text: impl Into<String>) -> Signed {
        let text = text.into();
        let signature = BASE64.encode(self.0.sign(&signed_bytes(purpose, &text)).to_bytes());
        Signed { text, signature }
    }

    /// None: it isn't for this key, or was changed.
    pub fn open(&self, sealed: &[u8]) -> Option<Vec<u8>> {
        SecretKey::from(self.0.to_scalar_bytes()).unseal(sealed).ok()
    }
}
