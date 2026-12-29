//! People with a list each, and a clock they share.
#![allow(dead_code)]

pub mod office;

use std::sync::Arc;
use std::sync::atomic::{AtomicI64, Ordering};

use postlab_core::connections::{Clock, Connections, Letter, system_clock};
use postlab_core::identity::{Id, Key};
use postlab_core::secrets::{MemorySecrets, Secrets};
use sha2::{Digest, Sha256};

use crate::common::unwatched;

pub struct Person {
    pub list: Arc<Connections>,
    pub keys: Arc<MemorySecrets>,
}

#[derive(Clone)]
pub struct World(Arc<AtomicI64>);

impl World {
    pub fn new() -> Self {
        Self(Arc::new(AtomicI64::new(1_800_000_000)))
    }

    /// For tests with a real App, which has a real clock.
    pub fn now() -> Self {
        Self(Arc::new(AtomicI64::new(system_clock()())))
    }

    pub fn clock(&self) -> Clock {
        let now = self.0.clone();
        Arc::new(move || now.load(Ordering::Relaxed))
    }

    pub fn pass(&self, seconds: i64) {
        self.0.fetch_add(seconds, Ordering::Relaxed);
    }

    pub fn person(&self, name: &str) -> Person {
        let keys = Arc::new(MemorySecrets::default());
        let list = Arc::new(Connections::open(None, keys.clone(), self.clock(), unwatched()));
        list.set_name(name).unwrap();
        Person { list, keys }
    }
}

impl Person {
    pub fn id(&self) -> Id {
        self.list.mailbox().unwrap().unwrap().id()
    }

    pub fn key(&self, account: &str) -> Key {
        Key::of(&self.keys.get(account).unwrap().unwrap()).unwrap()
    }

    pub fn link(&self) -> String {
        format!("https://example.test/connect#{}", self.list.link().unwrap())
    }

    /// What the service would let in.
    pub fn lets_in(&self, letter: &Letter) -> bool {
        let mailbox = self.list.mailbox().unwrap().unwrap();
        let hash: String = Sha256::digest(&letter.pass).iter().map(|b| format!("{b:02x}")).collect();
        letter.to == mailbox.id() && (hash == mailbox.link || mailbox.stamps.contains(&hash))
    }

    /// Everything written to `other` is brought there. Gives what was brought.
    pub fn send(&self, other: &Person) -> Vec<Letter> {
        let letters: Vec<_> = self.list.letters().into_iter().filter(|l| l.to == other.id()).collect();
        for letter in &letters {
            let welcome = other.lets_in(letter);
            if welcome {
                other.list.receive(&letter.bytes()).unwrap();
            }
            self.list.letter_done(letter, !welcome);
        }
        letters
    }

    pub fn knows(&self, other: &Person) -> bool {
        let mac = other.key("link-identity").id();
        let known = self.list.connections().iter().any(|c| c.card.person == other.id());
        assert_eq!(known, self.list.people().get(&mac) == Some(&other.id()));
        assert_eq!(known, self.list.known().contains(&mac));
        known
    }
}
