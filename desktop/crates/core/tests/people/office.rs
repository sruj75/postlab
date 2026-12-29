//! A stand-in for `service/`.

use std::collections::HashMap;
use std::sync::Mutex;
use std::sync::atomic::{AtomicBool, Ordering};

use postlab_core::connections::{Letter, Mailbox};
use postlab_core::identity::Id;
use postlab_core::mailbox::{MailError, PostOffice};
use sha2::{Digest, Sha256};

use super::Person;

#[derive(Default)]
pub struct Boxed {
    pub link: String,
    pub stamps: Vec<String>,
    pub waiting: Vec<(u64, Vec<u8>)>,
}

/// `service/`, as far as PostLab can tell.
#[derive(Default)]
pub struct FakeOffice {
    pub boxes: Mutex<HashMap<Id, Boxed>>,
    /// Everything it ever saw.
    pub seen: Mutex<Vec<(Id, Vec<u8>)>>,
    pub down: AtomicBool,
}

impl FakeOffice {
    fn up(&self) -> Result<std::sync::MutexGuard<'_, HashMap<Id, Boxed>>, MailError> {
        if self.down.load(Ordering::Relaxed) { Err(MailError::Failed) } else { Ok(self.boxes.lock().unwrap()) }
    }

    pub fn waiting_for(&self, person: &Person) -> usize {
        self.boxes.lock().unwrap().get(&person.id()).map_or(0, |b| b.waiting.len())
    }
}

impl PostOffice for FakeOffice {
    fn open(&self, mailbox: &Mailbox) -> Result<(), MailError> {
        let mut boxes = self.up()?;
        let mine = boxes.entry(mailbox.id()).or_default();
        (mine.link, mine.stamps) = (mailbox.link.clone(), mailbox.stamps.clone());
        Ok(())
    }

    fn waiting(&self, mailbox: &Mailbox) -> Result<Vec<(u64, Vec<u8>)>, MailError> {
        self.up()?.get(&mailbox.id()).map(|b| b.waiting.clone()).ok_or(MailError::NoMailbox)
    }

    fn fetched(&self, mailbox: &Mailbox, through: u64) -> Result<(), MailError> {
        self.up()?.get_mut(&mailbox.id()).unwrap().waiting.retain(|(n, _)| *n > through);
        Ok(())
    }

    fn leave(&self, letter: &Letter) -> Result<(), MailError> {
        let mut boxes = self.up()?;
        let pass: String = Sha256::digest(&letter.pass).iter().map(|b| format!("{b:02x}")).collect();
        let theirs = boxes.get_mut(&letter.to).ok_or(MailError::Ended)?;
        if theirs.link != pass && !theirs.stamps.contains(&pass) {
            return Err(MailError::Ended);
        }
        let mut seen = self.seen.lock().unwrap();
        seen.push((letter.to, letter.bytes()));
        theirs.waiting.push((seen.len() as u64, letter.bytes()));
        Ok(())
    }
}
