//! People with a list each, and a clock they share.
#![allow(dead_code)]

pub mod wire;

use std::sync::Arc;
use std::sync::atomic::{AtomicI64, Ordering};

use postlab_core::connections::{Clock, Connections, Letter, Taken, system_clock};
use postlab_core::identity::{Id, Key};
use postlab_core::secrets::{MemorySecrets, Secrets};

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
        let person = self.fresh();
        person.list.set_name(name).unwrap();
        person
    }

    /// A Mac on which PostLab was just opened.
    pub fn fresh(&self) -> Person {
        let keys = Arc::new(MemorySecrets::default());
        let list = Arc::new(Connections::open(None, keys.clone(), self.clock(), unwatched(), None));
        list.receive(""); // so it has its keys
        Person { list, keys }
    }
}

/// The whole link, from what comes after the address.
pub fn whole(link: &str) -> String {
    format!("https://example.test/connect/#{link}")
}

impl Person {
    pub fn key(&self, account: &str) -> Key {
        Key::of(&self.keys.get(account).unwrap().unwrap()).unwrap()
    }

    pub fn id(&self) -> Id {
        self.key("person").id()
    }

    /// What this Mac is known by.
    pub fn mac(&self) -> Id {
        self.key("link-identity").id()
    }

    /// A new one, for one person.
    pub fn link(&self) -> String {
        self.link_for(Some(7), Some(1))
    }

    pub fn link_for(&self, days: Option<u32>, places: Option<u32>) -> String {
        whole(&self.list.new_link(days, places).unwrap())
    }

    /// What there is for `other`.
    pub fn letters_to(&self, other: &Person) -> Vec<Letter> {
        self.list.letters().into_iter().filter(|letter| letter.mac == other.mac()).collect()
    }

    /// Everything written to `other` is brought there, one after another. Gives what was brought.
    pub fn send(&self, other: &Person) -> Vec<Letter> {
        let mut brought = vec![];
        while let Some(letter) = self.letters_to(other).into_iter().next() {
            // Whoever knows a Mac lets it in; everybody else has to be asked.
            assert!(letter.asks || other.list.people().contains_key(&self.mac()), "it never gets there");
            let how = other.list.receive(letter.sealed());
            assert_ne!(how, Taken::Later);
            self.list.letter_done(&letter, how);
            brought.push(letter);
        }
        brought
    }

    pub fn knows(&self, other: &Person) -> bool {
        let known = self.list.connections().iter().any(|c| c.card.person == other.id());
        assert_eq!(known, self.list.people().get(&other.mac()) == Some(&other.id()));
        known
    }

    /// Why pressing `other`'s link came to nothing.
    pub fn failed(&self, other: &Person) -> Option<Taken> {
        self.list.waiting().iter().find(|asked| asked.person == other.id())?.failed
    }
}

/// `one` presses a link of `two`'s.
pub fn connect(one: &Person, two: &Person) {
    one.list.connect(&two.link()).unwrap();
    one.send(two);
    two.send(one);
    assert!(one.knows(two) && two.knows(one));
}
