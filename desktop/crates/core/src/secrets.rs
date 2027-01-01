//! Host and renter keys: the Keychain on a Mac, one item per account under one service
//! (SPEC-app: Programs it starts). 0.2's items are read as they are.

use std::collections::HashMap;
use std::fmt;
use std::sync::Mutex;

use crate::keyfile;
use crate::sync::LockExt;

#[derive(Clone, Debug, PartialEq, Eq)]
pub struct SecretError(pub String);

impl fmt::Display for SecretError {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str(&self.0)
    }
}

pub trait Secrets: Send + Sync {
    /// None when nothing is stored for `account`.
    fn get(&self, account: &str) -> Result<Option<String>, SecretError>;
    /// Adds the secret, or replaces the one already there.
    fn set(&self, account: &str, secret: &str) -> Result<(), SecretError>;
    /// Removing one that isn't there is not an error.
    fn delete(&self, account: &str) -> Result<(), SecretError>;
}

/// The secret kept for `account`; the first time, 32 new random bytes.
pub fn load_or_create(keys: &dyn Secrets, account: &str) -> Result<String, SecretError> {
    // One at a time: the helper and the connections both want this Mac's ID at the very first start.
    static MAKING: Mutex<()> = Mutex::new(());
    let _one_at_a_time = MAKING.locked();
    if let Some(secret) = keys.get(account)?.filter(|s| !s.is_empty()) {
        return Ok(secret);
    }
    let secret = keyfile::generate();
    keys.set(account, &secret)?;
    Ok(secret)
}

pub struct Keychain {
    pub service: String,
}

impl Keychain {
    /// `service` is the app's bundle ID, so a check build keeps its own keys.
    pub fn new(service: impl Into<String>) -> Self {
        Self { service: service.into() }
    }

    fn entry(&self, account: &str) -> Result<keyring::Entry, SecretError> {
        keyring::Entry::new(&self.service, account).map_err(error)
    }
}

fn error(e: keyring::Error) -> SecretError {
    // Its text names the problem and the system's code, never the secret.
    SecretError(e.to_string())
}

impl Secrets for Keychain {
    fn get(&self, account: &str) -> Result<Option<String>, SecretError> {
        match self.entry(account)?.get_password() {
            Ok(secret) => Ok(Some(secret)),
            Err(keyring::Error::NoEntry) => Ok(None),
            Err(e) => Err(error(e)),
        }
    }

    fn set(&self, account: &str, secret: &str) -> Result<(), SecretError> {
        self.entry(account)?.set_password(secret).map_err(error)
    }

    fn delete(&self, account: &str) -> Result<(), SecretError> {
        match self.entry(account)?.delete_credential() {
            Ok(()) | Err(keyring::Error::NoEntry) => Ok(()),
            Err(e) => Err(error(e)),
        }
    }
}

/// Keeps secrets for as long as it lives. For tests.
#[derive(Default)]
pub struct MemorySecrets(Mutex<HashMap<String, String>>);

impl Secrets for MemorySecrets {
    fn get(&self, account: &str) -> Result<Option<String>, SecretError> {
        Ok(self.0.locked().get(account).cloned())
    }

    fn set(&self, account: &str, secret: &str) -> Result<(), SecretError> {
        self.0.locked().insert(account.into(), secret.into());
        Ok(())
    }

    fn delete(&self, account: &str) -> Result<(), SecretError> {
        self.0.locked().remove(account);
        Ok(())
    }
}
