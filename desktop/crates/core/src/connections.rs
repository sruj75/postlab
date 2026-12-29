//! The people this Mac is connected with (SPEC-connections): one asks, the other accepts, and from
//! then on each may use the other's Macs. Every Mac keeps its own list, and nothing here trusts
//! whoever carried a message: it's checked against the ID it's from.
//!
//! This file decides; `mailbox` carries. Whatever is received twice, late or out of order changes
//! nothing it shouldn't.

mod own;

use std::collections::{BTreeMap, BTreeSet};
use std::path::PathBuf;
use std::sync::{Arc, Mutex};

use base64::Engine;
use base64::engine::general_purpose::URL_SAFE_NO_PAD as BASE64;
use serde::{Deserialize, Serialize};
use sha2::{Digest, Sha256};

use crate::applog;
use crate::card::{Card, CardMac, MOST_MACS, tidy_name};
use crate::files::write_private;
use crate::helpers::Changed;
use crate::identity::{Id, Key, Signed};
use crate::keyfile;
use crate::link;
use crate::secrets::{SecretError, Secrets};
use crate::sharing;
use crate::sync::LockExt;

use own::{Adding, Main, OtherMac};
pub use own::{MyMac, NewMac, Person, PersonsMac};

/// The person's own key. Whoever has it is that person.
const PERSON_ACCOUNT: &str = "person";
pub const MOST_CONNECTIONS: usize = 50;
/// More than a mailbox holds.
const MOST_REQUESTS: usize = 100;
const MOST_SEEN: usize = 1000;
/// A request waits this long, in the mailbox and on the page.
const WAITS: i64 = 30 * DAY;
const DAY: i64 = 24 * 3600;
/// What a link begins with: somebody's, or one for another Mac of one's own.
const PERSON_LINK: &str = "1";
const MAC_LINK: &str = "mac1";

/// Seconds since 1970. Tests turn it forward.
pub type Clock = Arc<dyn Fn() -> i64 + Send + Sync>;

pub fn system_clock() -> Clock {
    Arc::new(|| time::OffsetDateTime::now_utc().unix_timestamp())
}

#[derive(Clone, Debug, PartialEq, Eq)]
pub enum Problem {
    /// The Keychain wouldn't open, and why.
    Keys(String),
    NoName,
    BadName,
    NotALink,
    OwnLink,
    /// 50 already, with those still waiting for an answer.
    Full,
    /// It was withdrawn, or has run out.
    NoRequest,
    /// This is one of somebody's other Macs.
    NotMain,
    MacsFull,
    OwnMacLink,
}

impl Problem {
    pub fn words(&self) -> String {
        match self {
            Self::Keys(why) => format!("Couldn't read this Mac's keys: {why}"),
            Self::NoName => "Say what you're called first.".into(),
            Self::BadName => "That name can't be used. Take 1 to 40 letters.".into(),
            Self::NotALink => "That isn't a whole PostLab link. Copy it again.".into(),
            Self::OwnLink => "That's your own link. Send it to somebody else.".into(),
            Self::Full => format!("You have {MOST_CONNECTIONS} connections, and more isn't possible yet."),
            Self::NoRequest => "That request is gone.".into(),
            Self::NotMain => "Do that on your main Mac: this one follows it.".into(),
            Self::MacsFull => format!("You have {MOST_MACS} Macs in PostLab, and more isn't possible yet."),
            Self::OwnMacLink => "Open this link on your other Mac.".into(),
        }
    }
}

impl From<SecretError> for Problem {
    fn from(e: SecretError) -> Self {
        Self::Keys(e.to_string())
    }
}

/// What a link says, before anything is done with it.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Opened {
    pub person: Id,
    pub name: String,
    /// It's for adding this Mac to that person's.
    pub adds_mac: bool,
}

/// Where asking somebody led.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Asked {
    Waiting,
    Connected,
}

/// A connection.
#[derive(Clone, Debug, PartialEq, Serialize, Deserialize)]
pub struct Connection {
    pub card: Card,
    pub since: i64,
    /// Lets them leave messages in my mailbox. New for each connection, so it also says which one a
    /// message is about.
    my_stamp: String,
    /// The same for me, in theirs.
    their_stamp: String,
}

/// One of a connection's Macs.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct TheirMac {
    /// Where runs are sent.
    pub id: Id,
    pub owner: String,
    pub lending: bool,
}

/// Somebody asked to connect with me.
#[derive(Clone, Debug, PartialEq, Serialize, Deserialize)]
pub struct Request {
    pub card: Card,
    pub sent: i64,
    /// Six digits, the same on both sides.
    pub number: String,
    their_stamp: String,
}

/// I asked somebody.
#[derive(Clone, Debug, PartialEq, Serialize, Deserialize)]
pub struct Waiting {
    pub person: Id,
    /// As in their link.
    pub name: String,
    pub sent: i64,
    pub number: String,
    /// Their link had ended by the time this arrived.
    pub ended: bool,
    my_stamp: String,
    /// The card they were sent.
    card: u64,
}

/// A sealed message on its way to a mailbox.
#[derive(Clone, Debug, PartialEq, Serialize, Deserialize)]
pub struct Letter {
    pub id: String,
    pub to: Id,
    /// What lets it into the mailbox: their link's, or a stamp.
    pub pass: String,
    /// It asks to connect, so their Macs don't know us yet and only the mailbox will do.
    pub asks: bool,
    /// Their Macs, where it can be brought as well.
    pub macs: Vec<Id>,
    sealed: String,
    written: i64,
}

impl Letter {
    pub fn bytes(&self) -> Vec<u8> {
        BASE64.decode(&self.sealed).unwrap_or_default()
    }
}

#[derive(Default, Serialize, Deserialize)]
#[serde(default)]
struct Book {
    /// Whose list this is. With another key in the Keychain, nobody on it knows us.
    me: Option<Id>,
    name: Option<String>,
    /// What the link lets others do: ask.
    link: String,
    card: Option<Card>,
    /// This Mac doesn't lend at the moment.
    not_lending: bool,
    connections: Vec<Connection>,
    requests: Vec<Request>,
    waiting: Vec<Waiting>,
    letters: Vec<Letter>,
    /// Requests that were answered, by their stamp and when they were sent: one that comes again
    /// isn't new.
    seen: Vec<(String, i64)>,

    // My other Macs, kept on the main one.
    adding: Option<Adding>,
    new_mac: Option<NewMac>,
    others: Vec<OtherMac>,
    list_number: u64,
    // On each of the others. Everything above but the name is empty there.
    joining: Option<Waiting>,
    main: Option<Main>,
}

#[derive(Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
struct Message {
    from: Id,
    to: Id,
    sent: i64,
    says: Says,
}

/// `stamp` is always the one that the reader gave the writer.
#[derive(Serialize, Deserialize)]
#[serde(rename_all = "snake_case", deny_unknown_fields)]
enum Says {
    Ask {
        card: Signed,
        link: String,
        answer_with: String,
    },
    Accept {
        stamp: String,
        card: Signed,
        answer_with: String,
    },
    /// My Macs or my name changed.
    Card {
        stamp: String,
        card: Signed,
    },
    Goodbye {
        stamp: String,
    },

    // Between one person's Macs.
    /// This Mac wants to be one of yours.
    Join {
        mac: CardMac,
        link: String,
        answer_with: String,
    },
    /// Who we're connected with, and which Macs are ours. Only those that changed.
    List {
        stamp: String,
        number: u64,
        people: Vec<Person>,
        answer_with: String,
    },
    /// This Mac was shared, or isn't any more.
    Lending {
        stamp: String,
        lending: bool,
    },
}

struct Me {
    person: Key,
    lends: Key,
    uses: Key,
    /// This one, on my own card.
    mac: CardMac,
}

pub struct Connections {
    path: Option<PathBuf>,
    keys: Arc<dyn Secrets>,
    clock: Clock,
    changed: Changed,
    me: Mutex<Option<Arc<Me>>>,
    book: Mutex<Book>,
}

impl Connections {
    /// Without a `path` it's kept in memory only.
    pub fn open(path: Option<PathBuf>, keys: Arc<dyn Secrets>, clock: Clock, changed: Changed) -> Self {
        let read = path.as_ref().and_then(|path| std::fs::read(path).ok());
        let book = read.map(|bytes| serde_json::from_slice::<Book>(&bytes));
        if let (Some(path), Some(Err(e))) = (&path, &book) {
            // Kept beside the new one: it's all that knows these people.
            applog::note(&format!("the list of connections can't be read ({e})"));
            let _ = std::fs::rename(path, path.with_extension("json.broken"));
        }
        let book = Mutex::new(book.and_then(Result::ok).unwrap_or_default());
        Self { path, keys, clock, changed, me: Mutex::default(), book }
    }

    /// Reads the keys once. It can ask the user, so never on a thread that mustn't wait.
    fn me(&self) -> Result<Arc<Me>, SecretError> {
        let mut known = self.me.locked();
        if let Some(me) = &*known {
            return Ok(me.clone());
        }
        let person = Key::kept(&*self.keys, PERSON_ACCOUNT)?;
        let lends = Key::kept(&*self.keys, sharing::IDENTITY_ACCOUNT)?;
        let uses = Key::kept(&*self.keys, link::IDENTITY_ACCOUNT)?;
        let me = Arc::new(Me { mac: CardMac::new(&person.id(), &lends, &uses), person, lends, uses });
        *known = Some(me.clone());
        drop(known);
        (self.changed)(); // there's a link to show now
        Ok(me)
    }

    /// Changes the list, saves it, and tells the app.
    fn change<T>(&self, change: impl FnOnce(&mut Writer) -> Result<T, Problem>) -> Result<T, Problem> {
        let me = self.me()?;
        let result = {
            let mut book = self.book.locked();
            book.belongs_to(&me.person.id());
            let mut writer = Writer { me: &me, book: &mut book, now: (self.clock)() };
            let result = change(&mut writer);
            writer.tell_my_macs();
            drop(writer);
            self.save(&book);
            result
        };
        (self.changed)();
        result
    }

    fn save(&self, book: &Book) {
        let Some(path) = &self.path else { return };
        let json = serde_json::to_vec(book).unwrap_or_default();
        if let Err(e) = write_private(path, &json) {
            applog::note(&format!("couldn't save the list of connections: {e}"));
        }
    }

    /// Mine, on whichever of my Macs.
    pub fn name(&self) -> Option<String> {
        let book = self.book.locked();
        book.myself().map(|(_, name)| name).or_else(|| book.name.clone())
    }

    pub fn set_name(&self, name: &str) -> Result<(), Problem> {
        let name = tidy_name(name).ok_or(Problem::BadName)?;
        self.change(|w| {
            w.on_the_main_mac()?;
            w.book.name = Some(name);
            w.my_card().map(drop)
        })
    }

    /// What comes after the address: it's never sent to a server.
    pub fn link(&self) -> Result<String, Problem> {
        let me = self.me()?.person.id();
        let book = self.book.locked();
        if book.main.is_some() {
            return Err(Problem::NotMain);
        }
        let name = book.name.as_ref().filter(|_| book.me == Some(me)).ok_or(Problem::NoName)?;
        Ok(link_text(PERSON_LINK, &me, &book.link, name))
    }

    /// The link if the keys were read. This never reads them: that can make the user wait.
    pub fn known_link(&self) -> Option<String> {
        self.me.try_lock().ok()?.as_ref()?;
        self.link().ok()
    }

    /// Ends the old link, and drops the requests nobody has answered.
    pub fn new_link(&self) -> Result<(), Problem> {
        self.change(|w| {
            w.on_the_main_mac()?;
            w.book.link = secret();
            let dropped: Vec<_> = w.book.requests.drain(..).map(|r| (r.their_stamp, r.sent)).collect();
            w.book.seen.extend(dropped);
            Ok(())
        })
    }

    /// Whose link it is, to be asked about before asking them.
    pub fn read_link(&self, text: &str) -> Result<Opened, Problem> {
        let LinkText { kind, person, name, .. } = LinkText::parse(text).ok_or(Problem::NotALink)?;
        let (book, adds_mac) = (self.book.locked(), kind == MAC_LINK);
        match book.me == Some(person) {
            true if adds_mac => Err(Problem::OwnMacLink),
            true => Err(Problem::OwnLink),
            false if book.main.is_some() => Err(Problem::NotMain),
            false => Ok(Opened { person, name, adds_mac }),
        }
    }

    /// Asks whoever the link belongs to.
    pub fn ask(&self, link: &str) -> Result<Asked, Problem> {
        let link = LinkText::parse(link).filter(|link| link.kind == PERSON_LINK).ok_or(Problem::NotALink)?;
        let number = shared_number(&self.me()?.person.id(), &link.person);
        self.change(|w| w.ask(link, number))
    }

    pub fn accept(&self, person: &Id) -> Result<(), Problem> {
        self.change(|w| w.accept(person))
    }

    /// They aren't told.
    pub fn decline(&self, person: &Id) -> Result<(), Problem> {
        self.change(|w| {
            let request = w.take_request(person).ok_or(Problem::NoRequest)?;
            w.book.seen.push((request.their_stamp, request.sent));
            Ok(())
        })
    }

    /// Takes back what I asked, or clears it away once it has ended.
    pub fn stop_waiting(&self, person: &Id) -> Result<(), Problem> {
        self.change(|w| {
            w.book.waiting.retain(|asked| asked.person != *person);
            w.book.letters.retain(|letter| letter.to != *person);
            Ok(())
        })
    }

    pub fn disconnect(&self, person: &Id) -> Result<(), Problem> {
        self.change(|w| {
            let Some(at) = w.book.connections.iter().position(|c| c.card.person == *person) else { return Ok(()) };
            let ended = w.book.connections.remove(at);
            w.book.letters.retain(|letter| letter.to != *person);
            w.write(person, lends(&ended.card), ended.their_stamp.clone(), Says::Goodbye { stamp: ended.their_stamp });
            Ok(())
        })
    }

    /// A message that arrived, whoever brought it. False: it changed nothing.
    pub fn receive(&self, sealed: &[u8]) -> Result<bool, Problem> {
        let me = self.me()?;
        let id = me.person.id();
        let Some(message) = Message::open(&me.person, sealed) else { return Ok(false) };
        let now = (self.clock)();
        if message.to != id || message.from == id || message.sent < now - WAITS || message.sent > now + DAY {
            return Ok(false);
        }
        let number = match message.says {
            Says::Ask { .. } | Says::Join { .. } => shared_number(&id, &message.from), // slow, so not while the list is held
            _ => String::new(),
        };
        let mut heard = false;
        self.change(|w| {
            heard = w.receive(message, number);
            Ok(())
        })?;
        Ok(heard)
    }

    pub fn connections(&self) -> Vec<Connection> {
        self.book.locked().connections.clone()
    }

    pub fn requests(&self) -> Vec<Request> {
        let since = (self.clock)() - WAITS;
        self.book.locked().requests.iter().filter(|r| r.sent >= since).cloned().collect()
    }

    pub fn waiting(&self) -> Vec<Waiting> {
        let since = (self.clock)() - WAITS;
        self.book.locked().waiting.iter().filter(|w| w.sent >= since).cloned().collect()
    }

    /// Every Mac that may use this one, and whose it is.
    pub fn people(&self) -> BTreeMap<Id, Id> {
        let book = self.book.locked();
        let theirs = book.everyone().into_iter().flat_map(|p| p.macs.into_iter().map(move |mac| (mac.uses, p.id)));
        let mine = book.myself().into_iter().flat_map(|(me, _)| {
            let others = book.my_others().into_iter();
            others.map(move |mac| (mac.uses, me))
        });
        theirs.chain(mine).collect()
    }

    /// The Macs I may use: my connections', and my own others.
    pub fn macs(&self) -> Vec<TheirMac> {
        let book = self.book.locked();
        let mine = book.myself().map(|(id, name)| Person { id, name, macs: book.my_others() });
        let macs = book.everyone().into_iter().chain(mine).flat_map(|Person { name, macs, .. }| {
            macs.into_iter().map(move |mac| TheirMac { id: mac.lends, owner: name.clone(), lending: mac.lending })
        });
        macs.collect()
    }

    /// Every Mac this one keeps in touch with, by what it's known by there: all of theirs, and my
    /// others.
    pub fn known(&self) -> BTreeSet<Id> {
        let book = self.book.locked();
        let theirs = book.everyone().into_iter().flat_map(|person| person.macs);
        theirs.chain(book.my_others()).map(|mac| mac.uses).collect()
    }

    /// Whether this Mac is shared: they see it on their page.
    pub fn set_lending(&self, lending: bool) -> Result<(), Problem> {
        if self.book.locked().not_lending != lending {
            return Ok(());
        }
        self.change(|w| {
            w.book.not_lending = !lending;
            if w.book.main.is_some() {
                w.tell_lending();
                Ok(())
            } else if w.book.name.is_some() {
                w.my_card().map(drop)
            } else {
                Ok(())
            }
        })
    }

    // For `mailbox`.

    /// What there is to carry and to tell the service, to notice when that changes. None until the
    /// keys were read: this never reads them.
    pub fn to_carry(&self) -> Option<Vec<String>> {
        self.me.try_lock().ok()?.as_ref()?;
        let book = self.book.locked();
        let stamps = book.stamps((self.clock)());
        Some(book.letters.iter().map(|l| &l.id).chain(stamps).chain([&book.link]).cloned().collect())
    }

    /// My mailbox's ID and key, and what it should let in: requests with my link, and messages
    /// with a stamp I gave out. None until there's a name, since nobody can have the link, or this
    /// Mac asks to be one of somebody's.
    pub fn mailbox(&self) -> Result<Option<Mailbox>, Problem> {
        let me = self.me()?;
        let book = self.book.locked();
        if (book.name.is_none() && book.joining.is_none()) || book.me != Some(me.person.id()) {
            return Ok(None);
        }
        let mut stamps: Vec<_> = book.stamps((self.clock)()).into_iter().map(|stamp| hash(stamp)).collect();
        stamps.sort();
        Ok(Some(Mailbox { me, link: hash(&book.link), stamps }))
    }

    pub fn letters(&self) -> Vec<Letter> {
        let since = (self.clock)() - WAITS;
        self.book.locked().letters.iter().filter(|l| l.written >= since).cloned().collect()
    }

    /// It arrived, or never will: their link ended, or they ended the connection.
    pub fn letter_done(&self, letter: &Letter, refused: bool) {
        let _ = self.change(|w| {
            w.book.letters.retain(|l| l.id != letter.id);
            if refused && letter.asks {
                w.book
                    .waiting
                    .iter_mut()
                    .chain(&mut w.book.joining)
                    .filter(|asked| asked.person == letter.to)
                    .for_each(|asked| asked.ended = true);
            }
            Ok(())
        });
    }
}

pub struct Mailbox {
    me: Arc<Me>,
    pub link: String,
    pub stamps: Vec<String>,
}

impl Mailbox {
    pub fn id(&self) -> Id {
        self.me.person.id()
    }

    pub fn sign(&self, text: &str) -> String {
        self.me.person.sign("mailbox", text).signature
    }
}

impl Book {
    fn belongs_to(&mut self, me: &Id) {
        if self.me != Some(*me) {
            let name = self.name.take();
            *self = Self { me: Some(*me), name, link: secret(), ..Self::default() };
        }
    }

    /// All I gave out that still count.
    fn stamps(&self, now: i64) -> Vec<&String> {
        let given = self.connections.iter().map(|c| &c.my_stamp).chain(self.waiting.iter().map(|w| &w.my_stamp));
        given.chain(self.my_macs_stamps(now)).collect()
    }
}

/// The list while it's being changed.
struct Writer<'a> {
    me: &'a Me,
    book: &'a mut Book,
    now: i64,
}

impl Writer<'_> {
    /// Mine as it is now. If it changed, everybody I'm connected with is sent the new one.
    fn my_card(&mut self) -> Result<(u64, Signed), Problem> {
        let name = self.book.name.clone().ok_or(Problem::NoName)?;
        let mut mac = self.me.mac.clone();
        mac.lending = !self.book.not_lending;
        // This one first: it's where the others bring what they have to say.
        let macs = [mac].into_iter().chain(self.book.others.iter().map(|other| other.mac.clone())).collect();
        let person = self.me.person.id();
        let old = self.book.card.take();
        let same = old.as_ref().is_some_and(|old| old.name == name && old.macs == macs);
        let number = match &old {
            Some(old) if same => old.number,
            // Never lower than one given out before, also when this list came from a backup.
            old => (self.now.max(0) as u64).max(old.as_ref().map_or(0, |old| old.number + 1)),
        };
        let card = Card { person, name, number, macs };
        let signed = card.signed(&self.me.person);
        self.book.card = Some(card);
        if !same {
            for Connection { card, their_stamp: stamp, .. } in self.book.connections.clone() {
                self.write(&card.person, lends(&card), stamp.clone(), Says::Card { stamp, card: signed.clone() });
            }
        }
        Ok((number, signed))
    }

    fn write(&mut self, to: &Id, macs: Vec<Id>, pass: String, says: Says) {
        let asks = matches!(says, Says::Ask { .. } | Says::Join { .. });
        let message = Message { from: self.me.person.id(), to: *to, sent: self.now, says };
        let sealed = BASE64.encode(message.seal(&self.me.person));
        self.book.letters.push(Letter { id: secret(), to: *to, pass, asks, macs, sealed, written: self.now });
    }

    fn take_request(&mut self, person: &Id) -> Option<Request> {
        let at = self.book.requests.iter().position(|r| r.card.person == *person && r.sent >= self.now - WAITS)?;
        Some(self.book.requests.remove(at))
    }

    fn is_connected(&self, person: &Id) -> bool {
        self.book.connections.iter().any(|c| c.card.person == *person)
    }

    fn ask(&mut self, link: LinkText, number: String) -> Result<Asked, Problem> {
        self.on_the_main_mac()?;
        let person = link.person;
        if person == self.me.person.id() {
            return Err(Problem::OwnLink);
        }
        let (card, signed) = self.my_card()?;
        if self.is_connected(&person) {
            return Ok(Asked::Connected);
        }
        if self.book.requests.iter().any(|r| r.card.person == person && r.sent >= self.now - WAITS) {
            return self.accept(&person).map(|()| Asked::Connected); // they asked first
        }
        self.book.waiting.retain(|asked| asked.person != person && asked.sent >= self.now - WAITS);
        if self.book.connections.len() + self.book.waiting.len() >= MOST_CONNECTIONS {
            return Err(Problem::Full);
        }
        self.book.letters.retain(|letter| letter.to != person);
        let my_stamp = secret();
        let says = Says::Ask { card: signed, link: link.pass.clone(), answer_with: my_stamp.clone() };
        self.write(&person, vec![], link.pass, says);
        let asked = Waiting { person, name: link.name, sent: self.now, number, ended: false, my_stamp, card };
        self.book.waiting.push(asked);
        Ok(Asked::Waiting)
    }

    fn accept(&mut self, person: &Id) -> Result<(), Problem> {
        if self.book.connections.len() >= MOST_CONNECTIONS {
            return Err(Problem::Full);
        }
        let (_, card) = self.my_card()?;
        let request = self.take_request(person).ok_or(Problem::NoRequest)?;
        let my_stamp = secret();
        self.answer(request, card, my_stamp);
        Ok(())
    }

    fn answer(&mut self, Request { card, sent, their_stamp, .. }: Request, my_card: Signed, my_stamp: String) {
        let stamp = their_stamp.clone();
        let says = Says::Accept { stamp: stamp.clone(), card: my_card, answer_with: my_stamp.clone() };
        self.write(&card.person, lends(&card), stamp.clone(), says);
        self.book.seen.push((stamp, sent));
        self.book.waiting.retain(|asked| asked.person != card.person);
        self.book.connections.push(Connection { card, since: self.now, my_stamp, their_stamp });
    }

    fn receive(&mut self, Message { from, sent, says, .. }: Message, number: String) -> bool {
        let card = |signed: &Signed| Card::check(signed).filter(|card| card.person == from);
        match says {
            Says::Ask { card: signed, link, answer_with: their_stamp } => {
                let known = |stamp: &String| {
                    self.book.seen.iter().any(|(seen, _)| seen == stamp)
                        || self.book.connections.iter().any(|c| c.their_stamp == *stamp)
                };
                if link != self.book.link || self.book.main.is_some() || known(&their_stamp) {
                    return false;
                }
                let Some(card) = card(&signed) else { return false };
                // They wouldn't ask if they still had us: they disconnected, or lost their list.
                self.book.connections.retain(|c| c.card.person != from);
                self.book.requests.retain(|r| r.card.person != from && r.sent >= self.now - WAITS);
                let request = Request { card, sent, number, their_stamp };
                let asked = self.book.waiting.iter().position(|asked| asked.person == from);
                let room = self.book.connections.len() < MOST_CONNECTIONS;
                if let (Some(at), true, Ok((_, mine))) = (asked, room, self.my_card()) {
                    // Each asked the other. The stamp they got with my request stays good.
                    let my_stamp = self.book.waiting.remove(at).my_stamp;
                    self.answer(request, mine, my_stamp);
                } else if self.book.requests.len() < MOST_REQUESTS {
                    self.book.requests.push(request);
                }
                true
            }
            Says::Accept { stamp, card: signed, answer_with } => {
                let Some(card) = card(&signed) else { return false };
                if let Some(c) = self.connection(&from, &stamp) {
                    if card.number > c.card.number {
                        c.card = card;
                    }
                    c.their_stamp = answer_with;
                    return true;
                }
                let asked = |w: &Waiting| w.person == from && w.my_stamp == stamp;
                let Some(at) = self.book.waiting.iter().position(asked) else { return false };
                if self.book.connections.len() >= MOST_CONNECTIONS {
                    return false;
                }
                let asked = self.book.waiting.remove(at);
                let (theirs, macs) = (answer_with.clone(), lends(&card));
                self.book.connections.push(Connection {
                    card,
                    since: self.now,
                    my_stamp: stamp,
                    their_stamp: answer_with,
                });
                if let Ok((number, card)) = self.my_card()
                    && number != asked.card
                {
                    self.write(&from, macs, theirs.clone(), Says::Card { stamp: theirs, card });
                }
                true
            }
            Says::Card { stamp, card: signed } => {
                let Some(card) = card(&signed) else { return false };
                match self.connection(&from, &stamp) {
                    Some(c) if card.number > c.card.number => c.card = card,
                    _ => return false,
                }
                true
            }
            Says::Join { mac, link, answer_with } => self.new_mac_asks(from, mac, &link, answer_with, number),
            Says::List { stamp, number, people, answer_with } => {
                self.hears_from_main(from, &stamp, number, people, answer_with)
            }
            Says::Lending { stamp, lending } => self.other_mac_lends(from, &stamp, sent, lending),
            Says::Goodbye { stamp } => {
                if self.mac_says_goodbye(from, &stamp) {
                    return true;
                }
                let before = self.book.connections.len() + self.book.waiting.len();
                self.book.connections.retain(|c| c.card.person != from || c.my_stamp != stamp);
                // Accepted and ended again, and this came first.
                self.book.waiting.retain(|asked| asked.person != from || asked.my_stamp != stamp);
                before != self.book.connections.len() + self.book.waiting.len()
            }
        }
    }

    fn connection(&mut self, person: &Id, my_stamp: &str) -> Option<&mut Connection> {
        self.book.connections.iter_mut().find(|c| c.card.person == *person && c.my_stamp == my_stamp)
    }
}

impl Drop for Writer<'_> {
    /// Forgets what has run out.
    fn drop(&mut self) {
        let since = self.now - WAITS;
        self.tell_again(since);
        self.book.letters.retain(|letter| letter.written >= since);
        self.book.seen.retain(|(_, sent)| *sent >= since);
        let extra = self.book.seen.len().saturating_sub(MOST_SEEN);
        self.book.seen.drain(..extra);
    }
}

impl Message {
    /// The signature, then the text: both belong to the writer, and only the reader can open it.
    fn seal(&self, writer: &Key) -> Vec<u8> {
        let signed = writer.sign("message", serde_json::to_string(self).expect("a message is plain data"));
        self.to.seal(format!("{}.{}", signed.signature, signed.text).as_bytes())
    }

    fn open(reader: &Key, sealed: &[u8]) -> Option<Self> {
        let opened = String::from_utf8(reader.open(sealed)?).ok()?;
        let (signature, text) = opened.split_once('.')?;
        let signed = Signed { text: text.into(), signature: signature.into() };
        let message: Self = serde_json::from_str(&signed.text).ok()?;
        signed.is_by(&message.from, "message").then_some(message)
    }
}

struct LinkText {
    /// PERSON_LINK or MAC_LINK.
    kind: String,
    person: Id,
    pass: String,
    name: String,
}

impl LinkText {
    /// From the whole link, however it was pasted, or only what's behind the `#`.
    fn parse(text: &str) -> Option<Self> {
        let text = text.trim();
        let text = text.rsplit_once('#').map_or(text, |(_, after)| after);
        let mut parts = text.split('.');
        let (Some(kind @ (PERSON_LINK | MAC_LINK)), Some(person), Some(pass), Some(name), None) =
            (parts.next(), parts.next(), parts.next(), parts.next(), parts.next())
        else {
            return None;
        };
        let person: [u8; 32] = BASE64.decode(person).ok()?.try_into().ok()?;
        let name = String::from_utf8(BASE64.decode(name).ok()?).ok()?;
        let good = pass.len() == 43 && pass.bytes().all(|b| b.is_ascii_alphanumeric() || b == b'-' || b == b'_');
        let (person, name) = (person.try_into().ok()?, tidy_name(&name)?);
        good.then_some(Self { kind: kind.into(), person, pass: pass.into(), name })
    }
}

fn link_text(kind: &str, person: &Id, pass: &str, name: &str) -> String {
    format!("{kind}.{}.{pass}.{}", BASE64.encode(person.bytes()), BASE64.encode(name))
}

fn lends(card: &Card) -> Vec<Id> {
    card.macs.iter().map(|mac| mac.lends).collect()
}

fn secret() -> String {
    keyfile::generate()
}

/// All that the mailbox is told about a stamp or a link.
fn hash(secret: &str) -> String {
    Sha256::digest(secret).iter().map(|byte| format!("{byte:02x}")).collect()
}

/// Six digits that two people can compare. Made from 128 MB, so it takes hours rather than a moment
/// to find an ID that gives the same ones.
fn shared_number(one: &Id, two: &Id) -> String {
    let (first, second) = if one <= two { (one, two) } else { (two, one) };
    let mut hash =
        Sha256::new().chain_update("PostLab number 1").chain_update(first.bytes()).chain_update(second.bytes());
    let block = [0; 1 << 16];
    (0..2048).for_each(|_| hash.update(block));
    let hash = hash.finalize();
    let number = u32::from_be_bytes([hash[0], hash[1], hash[2], hash[3]]) % 1_000_000;
    format!("{:03} {:03}", number / 1000, number % 1000)
}
