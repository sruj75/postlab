//! Small helpers for state shared between threads.

use std::sync::{Mutex, MutexGuard, PoisonError};

/// Locks, and carries on if another thread panicked while holding the lock: one broken job page
/// shouldn't take sharing down with it.
pub trait LockExt<T> {
    fn locked(&self) -> MutexGuard<'_, T>;
}

impl<T> LockExt<T> for Mutex<T> {
    fn locked(&self) -> MutexGuard<'_, T> {
        self.lock().unwrap_or_else(PoisonError::into_inner)
    }
}
