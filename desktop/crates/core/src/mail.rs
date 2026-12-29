//! Carries `connections`' letters from Mac to Mac (SPEC-connections: From Mac to Mac). Each stays on
//! the list until the app over there has saved what's in it, and those to one Mac go one after
//! another. What a message means is decided in `connections`.

use std::collections::{HashMap, HashSet};
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::mpsc::{self, RecvTimeoutError, Sender};
use std::sync::{Arc, Weak};
use std::thread;
use std::time::{Duration, Instant};

use crate::connections::{Connections, Letter, Taken};
use crate::identity::Id;
use crate::keyfile;

/// After somebody said "later".
const AGAIN_AFTER: Duration = Duration::from_secs(30);

/// What the helper has for us.
#[derive(Clone, Debug, PartialEq, Eq)]
pub enum Post {
    /// A new helper: it knows of nothing that was on its way.
    Fresh,
    There(Id),
    Gone(Id),
    /// From a Mac we know, with that Mac's number.
    Message {
        from: Id,
        n: u64,
        sealed: String,
    },
    /// From one that we may not know, with the helper's number.
    Stranger {
        n: u64,
        sealed: String,
    },
    /// What became of one of ours.
    Took {
        from: Id,
        n: u64,
        how: Taken,
    },
}

/// The helper, as far as letters go.
pub trait Carrier: Send + Sync {
    fn is_there(&self, mac: &Id) -> bool;
    /// To a Mac that's there.
    fn send(&self, mac: &Id, n: u64, sealed: &str);
    /// To one that may not know us, for as long as it takes. `slowly`: nobody waits for it.
    fn ask(&self, mac: &Id, n: u64, sealed: &str, slowly: bool);
    fn stop_asking(&self, n: u64);
    fn took(&self, mac: &Id, n: u64, how: Taken);
    fn answer(&self, n: u64, how: Taken);
}

enum News {
    Look,
    Post(Post),
}

pub struct Mail {
    news: Sender<News>,
    /// It's about to look anyway.
    looks: Arc<AtomicBool>,
}

impl Mail {
    pub fn new(connections: Arc<Connections>, carrier: Weak<dyn Carrier>) -> Self {
        let (news, heard) = mpsc::channel();
        let looks = Arc::<AtomicBool>::default();
        let about_to = looks.clone();
        thread::spawn(move || {
            let mut bag =
                Bag { connections, carrier, out: HashMap::new(), rests: HashMap::new(), last: first_number() };
            loop {
                let news = match heard.recv_timeout(AGAIN_AFTER) {
                    Ok(news) => news,
                    Err(RecvTimeoutError::Timeout) => News::Look,
                    Err(RecvTimeoutError::Disconnected) => return,
                };
                if matches!(news, News::Look) {
                    about_to.store(false, Ordering::SeqCst);
                }
                let Some(carrier) = bag.carrier.upgrade() else { return };
                if let News::Post(post) = news {
                    bag.take(post, &*carrier);
                }
                bag.look(&*carrier);
            }
        });
        Self { news, looks }
    }

    /// Something may have been written, or taken back.
    pub fn look(&self) {
        if !self.looks.swap(true, Ordering::SeqCst) {
            let _ = self.news.send(News::Look);
        }
    }

    /// In the order the helper said it.
    pub fn take(&self, post: Post) {
        let _ = self.news.send(News::Post(post));
    }
}

/// So a number from before a restart of PostLab isn't taken for one of ours.
fn first_number() -> u64 {
    u64::from(u32::from_be_bytes(keyfile::random())) << 16
}

/// A letter on its way.
struct Out {
    letter: Letter,
    asked: bool,
    slowly: bool,
}

struct Bag {
    connections: Arc<Connections>,
    carrier: Weak<dyn Carrier>,
    /// By number. At most one for each Mac.
    out: HashMap<u64, Out>,
    /// Macs that said "later".
    rests: HashMap<Id, Instant>,
    last: u64,
}

impl Bag {
    fn take(&mut self, post: Post, carrier: &dyn Carrier) {
        match post {
            Post::Fresh => self.out.clear(),
            Post::There(_) => {}
            Post::Gone(mac) => self.out.retain(|_, out| out.asked || out.letter.mac != mac),
            Post::Message { from, n, sealed } => carrier.took(&from, n, self.connections.receive(&sealed)),
            Post::Stranger { n, sealed } => carrier.answer(n, self.connections.receive(&sealed)),
            Post::Took { from, n, how } => {
                // Only the Mac it was for can say so.
                if self.out.get(&n).is_none_or(|out| out.letter.mac != from) {
                    return;
                }
                let Some(out) = self.out.remove(&n) else { return };
                if how == Taken::Later {
                    self.rests.insert(out.letter.mac, Instant::now() + AGAIN_AFTER);
                } else {
                    self.connections.letter_done(&out.letter, how);
                }
            }
        }
    }

    /// Sends whatever can go now.
    fn look(&mut self, carrier: &dyn Carrier) {
        self.rests.retain(|_, until| *until > Instant::now());
        let letters = self.connections.letters();
        self.out.retain(|n, out| {
            let still = letters.iter().any(|letter| letter.id == out.letter.id);
            // Taken back, or it's time to ask less often.
            let keep = still && (!out.asked || out.slowly == self.connections.is_old(&out.letter));
            if !keep && out.asked {
                carrier.stop_asking(*n);
            }
            keep
        });
        let mut busy: HashSet<Id> = self.out.values().map(|out| out.letter.mac).collect();
        busy.extend(self.rests.keys());
        for letter in letters {
            if !busy.insert(letter.mac) {
                continue; // one after another
            }
            if !letter.asks && !carrier.is_there(&letter.mac) {
                continue; // it goes once they are
            }
            self.last += 1;
            let slowly = self.connections.is_old(&letter);
            if letter.asks {
                carrier.ask(&letter.mac, self.last, letter.sealed(), slowly);
            } else {
                carrier.send(&letter.mac, self.last, letter.sealed());
            }
            self.out.insert(self.last, Out { asked: letter.asks, slowly, letter });
        }
    }
}
