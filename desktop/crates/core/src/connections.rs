//! The people this Mac is connected with (SPEC-connections): one sends a link, the other presses it,
//! and from then on each may use the other's Macs. Every Mac keeps its own list, and nothing here
//! trusts whoever carried a message: it's checked against the ID it's from.
//!
//! This file decides; `mail` carries. Whatever is received twice, late or out of order changes
//! nothing it shouldn't.

mod own;

use std::collections::BTreeMap;
use std::path::PathBuf;
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::{Arc, Mutex};

use base64::Engine;
use base64::engine::general_purpose::URL_SAFE_NO_PAD as BASE64;
use serde::{Deserialize, Serialize};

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
pub use own::{MyMac, Person, PersonsMac};

/// The person's own key. Whoever has it is that person.
const PERSON_ACCOUNT: &str = "person";
/// An invitation works this long, unless its maker says otherwise.
const DAYS: u32 = 7;
const DAY: i64 = 24 * 3600;
/// Whoever hasn't been there for this long is tried less often.
const PATIENCE: i64 = 7 * DAY;
/// What a link begins with: an invitation, or one for another Mac of one's own.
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
    BadName,
    NotALink,
    OwnLink,
    /// Already, with this one.
    Connected(String),
    /// This is one of somebody's other Macs.
    NotMain,
    MacsFull,
    OwnMacLink,
}

impl Problem {
    pub fn words(&self) -> String {
        match self {
            Self::Keys(why) => format!("Couldn't read this Mac's keys: {why}"),
            Self::BadName => "That name can't be used. Take 1 to 40 letters.".into(),
            Self::NotALink => "This link isn't complete. Copy the whole link.".into(),
            Self::OwnLink => "That's your own link. Send it to somebody else.".into(),
            Self::Connected(name) => format!("You're connected with {name} already."),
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

/// What became of a message, as whoever got it says.
#[derive(Clone, Copy, Debug, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "lowercase")]
pub enum Taken {
    /// It's on their disk.
    Saved,
    /// It means nothing there, or nothing any more.
    Ended,
    /// As many as that link was for have used it.
    Used,
    /// Not now. It has to come again.
    Later,
}

/// What a link says, before anything is done with it.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Opened {
    pub person: Id,
    pub name: String,
    /// It's for adding this Mac to that person's.
    pub adds_mac: bool,
}

/// A connection.
#[derive(Clone, Debug, PartialEq, Serialize, Deserialize)]
pub struct Connection {
    pub card: Card,
    pub since: i64,
    /// They put it in what they write to me. New for each connection, so it says which one that's
    /// about.
    my_stamp: String,
    /// The same, for what I write to them.
    their_stamp: String,
}

/// One of a connection's Macs.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct TheirMac {
    /// Where runs are sent.
    pub id: Id,
    /// What it's known by.
    pub uses: Id,
    pub owner: String,
}

/// A link I made. Whoever presses it is connected with me, and not with the others who did.
#[derive(Clone, Debug, PartialEq, Serialize, Deserialize)]
pub struct Invitation {
    pub secret: String,
    /// What comes after the address: it's never sent to a server.
    pub link: String,
    pub made: i64,
    /// None: until it's cancelled.
    pub until: Option<i64>,
    /// How many people it's for. None: as many as press it.
    pub places: Option<u32>,
    /// Also those who have left since: they may come back, and don't take a second place.
    pub joined: Vec<Id>,
    /// I disconnected them while it was open.
    refuses: Vec<Id>,
}

impl Invitation {
    fn works(&self, now: i64) -> bool {
        self.until.is_none_or(|until| until > now)
    }

    fn is_full(&self) -> bool {
        self.places.is_some_and(|places| self.joined.len() >= places as usize)
    }
}

/// I pressed somebody's link, and haven't heard from them.
#[derive(Clone, Debug, PartialEq, Serialize, Deserialize)]
pub struct Waiting {
    pub person: Id,
    /// As in their link.
    pub name: String,
    /// It won't come to anything: the link was used, or has ended.
    pub failed: Option<Taken>,
    /// Of theirs: the one to tell.
    mac: Id,
    secret: String,
    my_stamp: String,
    /// The card they were sent.
    card: u64,
}

/// A sealed message on its way to somebody's main Mac.
#[derive(Clone, Debug, PartialEq, Serialize, Deserialize)]
pub struct Letter {
    pub id: String,
    pub to: Id,
    pub mac: Id,
    /// That Mac may not know this one, so it has to be asked to take it.
    pub asks: bool,
    kind: Kind,
    sealed: String,
    written: i64,
}

#[derive(Clone, Copy, Debug, PartialEq, Eq, Serialize, Deserialize)]
enum Kind {
    Connect,
    Welcome,
    Card,
    Goodbye,
    Join,
    List,
}

impl Letter {
    pub fn sealed(&self) -> &str {
        &self.sealed
    }
}

#[derive(Default, Serialize, Deserialize)]
#[serde(default)]
struct Book {
    /// Whose list this is. With another key in the Keychain, nobody on it knows us.
    me: Option<Id>,
    name: Option<String>,
    card: Option<Card>,
    /// Full ones stay until they'd have ended, to be able to say so.
    links: Vec<Invitation>,
    connections: Vec<Connection>,
    waiting: Vec<Waiting>,
    letters: Vec<Letter>,

    // My other Macs, kept on the main one.
    adding: Option<Adding>,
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
    says: Says,
}

/// `stamp` is always the one that the reader gave the writer.
#[derive(Serialize, Deserialize)]
#[serde(rename_all = "snake_case", deny_unknown_fields)]
enum Says {
    /// I pressed your link.
    Connect {
        secret: String,
        card: Signed,
        answer_with: String,
    },
    /// And we're connected.
    Welcome {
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
    /// Your link for another Mac was opened on this one.
    Join {
        secret: String,
        mac: CardMac,
        answer_with: String,
    },
    /// Who we're connected with, and which Macs are ours. Only those that changed.
    List {
        stamp: String,
        number: u64,
        people: Vec<Person>,
        answer_with: String,
    },
}

impl Says {
    fn kind(&self) -> Kind {
        match self {
            Self::Connect { .. } => Kind::Connect,
            Self::Welcome { .. } => Kind::Welcome,
            Self::Card { .. } => Kind::Card,
            Self::Goodbye { .. } => Kind::Goodbye,
            Self::Join { .. } => Kind::Join,
            Self::List { .. } => Kind::List,
        }
    }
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
    /// Until the user changes it.
    called: String,
    me: Mutex<Option<Arc<Me>>>,
    book: Mutex<Book>,
    /// What's in `book` isn't on the disk yet: it didn't fit, for example.
    unsaved: AtomicBool,
}

impl Connections {
    /// Without a `path` it's kept in memory only. `called`: the name of this Mac's account.
    pub fn open(
        path: Option<PathBuf>,
        keys: Arc<dyn Secrets>,
        clock: Clock,
        changed: Changed,
        called: Option<&str>,
    ) -> Self {
        let called = called.and_then(tidy_name).unwrap_or_else(|| "My Mac".into());
        let read = path.as_ref().and_then(|path| std::fs::read(path).ok());
        let book = read.map(|bytes| serde_json::from_slice::<Book>(&bytes));
        if let (Some(path), Some(Err(e))) = (&path, &book) {
            // Kept beside the new one: it's all that knows these people.
            applog::note(&format!("the list of connections can't be read ({e})"));
            let _ = std::fs::rename(path, path.with_extension("json.broken"));
        }
        let book = Mutex::new(book.and_then(Result::ok).unwrap_or_default());
        Self { path, keys, clock, changed, called, me: Mutex::default(), book, unsaved: AtomicBool::new(false) }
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
        Ok(me)
    }

    /// Changes the list, saves it, and tells the app.
    fn change<T>(&self, change: impl FnOnce(&mut Writer) -> Result<T, Problem>) -> Result<T, Problem> {
        let me = self.me()?;
        let result = {
            let mut book = self.book.locked();
            let result = Writer::on(&me, &mut book, (self.clock)(), &self.called).write_with(change);
            self.save(&book);
            result
        };
        (self.changed)();
        result
    }

    /// False if it couldn't be.
    fn save(&self, book: &Book) -> bool {
        let Some(path) = &self.path else { return true };
        let json = serde_json::to_vec(book).unwrap_or_default();
        let saved = write_private(path, &json);
        if let Err(e) = &saved {
            applog::note(&format!("couldn't save the list of connections: {e}"));
        }
        self.unsaved.store(saved.is_err(), Ordering::Relaxed);
        saved.is_ok()
    }

    /// Mine, on whichever of my Macs.
    pub fn name(&self) -> String {
        let book = self.book.locked();
        book.myself(&self.called).map_or_else(|| book.my_name(&self.called), |(_, name)| name)
    }

    pub fn set_name(&self, name: &str) -> Result<(), Problem> {
        let name = tidy_name(name).ok_or(Problem::BadName)?;
        self.change(|w| {
            w.on_the_main_mac()?;
            w.book.name = Some(name);
            w.my_card();
            // It's in the links too. Those that were sent already go on working.
            let links = w.book.links.iter().map(|i| w.link(PERSON_LINK, &i.secret)).collect::<Vec<_>>();
            w.book.links.iter_mut().zip(links).for_each(|(i, link)| i.link = link);
            Ok(())
        })
    }

    /// The newest link that still works, or a new one for a week and for everybody. Gives what comes
    /// after the address.
    pub fn invite(&self) -> Result<String, Problem> {
        self.change(|w| {
            w.on_the_main_mac()?;
            let newest = w.book.open_links(w.now).next_back().map(|i| i.link.clone());
            Ok(newest.unwrap_or_else(|| w.new_link(Some(DAYS), None)))
        })
    }

    /// A link that works for so many days and so many people. None: until it's cancelled, and for as
    /// many as press it. The others go on working.
    pub fn new_link(&self, days: Option<u32>, places: Option<u32>) -> Result<String, Problem> {
        self.change(|w| {
            w.on_the_main_mac()?;
            Ok(w.new_link(days, places))
        })
    }

    /// Those that somebody can still use, the newest first.
    pub fn invitations(&self) -> Vec<Invitation> {
        self.book.locked().open_links((self.clock)()).rev().cloned().collect()
    }

    /// Nobody can use that link any more. Those who have stay connected.
    pub fn cancel_invitation(&self, secret: &str) -> Result<(), Problem> {
        self.change(|w| {
            w.book.links.retain(|i| i.secret != secret);
            Ok(())
        })
    }

    /// Whose link it is, to be asked about before anything is done with it.
    pub fn read_link(&self, text: &str) -> Result<Opened, Problem> {
        let LinkText { kind, person, name, .. } = LinkText::parse(text).ok_or(Problem::NotALink)?;
        let (book, adds_mac) = (self.book.locked(), kind == MAC_LINK);
        match book.me == Some(person) {
            true if adds_mac => Err(Problem::OwnMacLink),
            true => Err(Problem::OwnLink),
            false if book.main.is_some() => Err(Problem::NotMain),
            false if !adds_mac => book.not_connected(&person).map(|()| Opened { person, name, adds_mac }),
            false => Ok(Opened { person, name, adds_mac }),
        }
    }

    /// Uses somebody's invitation. They're told as soon as both Macs are on, and then we're
    /// connected.
    pub fn connect(&self, link: &str) -> Result<(), Problem> {
        let link = LinkText::parse(link).filter(|link| link.kind == PERSON_LINK).ok_or(Problem::NotALink)?;
        self.change(|w| w.connect(link))
    }

    /// Takes it back, or clears it away once it has failed.
    pub fn stop_waiting(&self, person: &Id) -> Result<(), Problem> {
        self.change(|w| {
            w.book.waiting.retain(|asked| asked.person != *person);
            w.book.letters.retain(|letter| letter.to != *person || letter.kind != Kind::Connect);
            Ok(())
        })
    }

    /// The links that are open now don't let them back in. One that's made later does.
    pub fn disconnect(&self, person: &Id) -> Result<(), Problem> {
        self.change(|w| {
            let Some(at) = w.book.connections.iter().position(|c| c.card.person == *person) else { return Ok(()) };
            let ended = w.book.connections.remove(at);
            w.book.letters.retain(|letter| letter.to != *person);
            w.write(person, main_mac(&ended.card), Says::Goodbye { stamp: ended.their_stamp });
            // Otherwise they'd press it again and be back.
            w.book.links.iter_mut().filter(|i| !i.refuses.contains(person)).for_each(|i| i.refuses.push(*person));
            Ok(())
        })
    }

    /// A message that arrived, whoever brought it. Whatever it changed is on the disk when this
    /// returns `Saved`.
    pub fn receive(&self, sealed: &str) -> Taken {
        let Ok(me) = self.me() else { return Taken::Later };
        let message = BASE64.decode(sealed).ok().and_then(|sealed| Message::open(&me.person, &sealed));
        let Some(message) = message.filter(|m| m.to == me.person.id() && m.from != m.to) else { return Taken::Ended };
        {
            let mut book = self.book.locked();
            let mut taken = Taken::Ended;
            let _ = Writer::on(&me, &mut book, (self.clock)(), &self.called).write_with(|w| {
                taken = w.receive(message);
                Ok(())
            });
            let changed = taken == Taken::Saved || self.unsaved.load(Ordering::Relaxed);
            if changed && !self.save(&book) {
                return Taken::Later;
            }
            if taken != Taken::Saved {
                return taken;
            }
        }
        (self.changed)();
        Taken::Saved
    }

    pub fn connections(&self) -> Vec<Connection> {
        self.book.locked().connections.clone()
    }

    pub fn waiting(&self) -> Vec<Waiting> {
        self.book.locked().waiting.clone()
    }

    /// Every Mac that may use this one, and whose it is.
    pub fn people(&self) -> BTreeMap<Id, Id> {
        let book = self.book.locked();
        let main = book.main.iter().map(Main::mac);
        let theirs = book.everyone().into_iter().flat_map(|p| p.macs.into_iter().map(move |mac| (mac.uses, p.id)));
        let mine = book.myself(&self.called).into_iter().flat_map(|(me, _)| {
            let others = book.my_others().into_iter();
            others.map(move |mac| (mac.uses, me))
        });
        main.chain(theirs).chain(mine).collect()
    }

    /// The Macs I may use: my connections', and my own others.
    pub fn macs(&self) -> Vec<TheirMac> {
        let book = self.book.locked();
        let mine = book.myself(&self.called).map(|(id, name)| Person { id, name, macs: book.my_others() });
        let macs = book.everyone().into_iter().chain(mine).flat_map(|Person { name, macs, .. }| {
            macs.into_iter().map(move |mac| TheirMac { id: mac.lends, uses: mac.uses, owner: name.clone() })
        });
        macs.collect()
    }

    // For `mail`.

    /// What hasn't arrived yet, the oldest first.
    pub fn letters(&self) -> Vec<Letter> {
        self.book.locked().letters.clone()
    }

    /// Whoever is still off may never come back.
    pub fn is_old(&self, letter: &Letter) -> bool {
        letter.written + PATIENCE < (self.clock)()
    }

    /// What the Mac it was for said about it.
    pub fn letter_done(&self, letter: &Letter, how: Taken) {
        let _ = self.change(|w| {
            let before = w.book.letters.len();
            w.book.letters.retain(|l| l.id != letter.id);
            if w.book.letters.len() != before {
                w.answered(letter, how);
            }
            Ok(())
        });
    }
}

impl Book {
    fn belongs_to(&mut self, me: &Id) {
        if self.me != Some(*me) {
            *self = Self { me: Some(*me), name: self.name.take(), ..Self::default() };
        }
    }

    fn my_name(&self, called: &str) -> String {
        self.name.clone().unwrap_or_else(|| called.into())
    }

    fn open_links(&self, now: i64) -> impl DoubleEndedIterator<Item = &Invitation> {
        self.links.iter().filter(move |i| i.works(now) && !i.is_full())
    }

    fn not_connected(&self, person: &Id) -> Result<(), Problem> {
        match self.connections.iter().find(|c| c.card.person == *person) {
            Some(known) => Err(Problem::Connected(known.card.name.clone())),
            None => Ok(()),
        }
    }
}

/// The list while it's being changed.
struct Writer<'a> {
    me: &'a Me,
    book: &'a mut Book,
    now: i64,
    called: &'a str,
}

impl<'a> Writer<'a> {
    fn on(me: &'a Me, book: &'a mut Book, now: i64, called: &'a str) -> Self {
        book.belongs_to(&me.person.id());
        Self { me, book, now, called }
    }

    fn write_with<T>(mut self, change: impl FnOnce(&mut Self) -> Result<T, Problem>) -> Result<T, Problem> {
        let result = change(&mut self);
        self.tell_my_macs();
        let now = self.now;
        self.book.links.retain(|i| i.works(now));
        result
    }
}

impl Writer<'_> {
    /// Mine as it is now. If it changed, everybody I'm connected with is sent the new one.
    fn my_card(&mut self) -> (u64, Signed) {
        let name = self.book.my_name(self.called);
        // This one first: it's where the others bring what they have to say.
        let macs =
            [self.me.mac.clone()].into_iter().chain(self.book.others.iter().map(|other| other.mac.clone())).collect();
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
                // The one before it is out of date.
                self.book.letters.retain(|l| l.to != card.person || l.kind != Kind::Card);
                self.write(&card.person, main_mac(&card), Says::Card { stamp, card: signed.clone() });
            }
        }
        (number, signed)
    }

    fn link(&self, kind: &str, secret: &str) -> String {
        let [person, mac] = [&self.me.person, &self.me.uses].map(|key| BASE64.encode(key.id().bytes()));
        format!("{kind}.{person}.{mac}.{secret}.{}", BASE64.encode(self.book.my_name(self.called)))
    }

    fn new_link(&mut self, days: Option<u32>, places: Option<u32>) -> String {
        let secret = secret();
        let link = self.link(PERSON_LINK, &secret);
        self.book.links.push(Invitation {
            secret,
            link: link.clone(),
            made: self.now,
            until: days.map(|days| self.now + i64::from(days) * DAY),
            places,
            joined: vec![],
            refuses: vec![],
        });
        link
    }

    fn write(&mut self, to: &Id, mac: Id, says: Says) {
        let kind = says.kind();
        let sealed = BASE64.encode(Message { from: self.me.person.id(), to: *to, says }.seal(&self.me.person));
        let asks = !matches!(kind, Kind::Card | Kind::List);
        self.book.letters.push(Letter { id: secret(), to: *to, mac, asks, kind, sealed, written: self.now });
    }

    fn connect(&mut self, link: LinkText) -> Result<(), Problem> {
        self.on_the_main_mac()?;
        let person = link.person;
        if person == self.me.person.id() {
            return Err(Problem::OwnLink);
        }
        let (number, card) = self.my_card();
        self.book.not_connected(&person)?;
        let same = |asked: &Waiting| asked.person == person && asked.secret == link.secret && asked.failed.is_none();
        if self.book.waiting.iter().any(same) {
            return Ok(()); // pressed twice
        }
        self.book.waiting.retain(|asked| asked.person != person);
        self.book.letters.retain(|letter| letter.to != person);
        let my_stamp = secret();
        let says = Says::Connect { secret: link.secret.clone(), card, answer_with: my_stamp.clone() };
        self.write(&person, link.mac, says);
        self.book.waiting.push(Waiting {
            person,
            name: link.name,
            failed: None,
            mac: link.mac,
            secret: link.secret,
            my_stamp,
            card: number,
        });
        Ok(())
    }

    /// Changes something only if it gives `Saved`.
    fn receive(&mut self, Message { from, says, .. }: Message) -> Taken {
        let card = |signed: &Signed| Card::check(signed).filter(|card| card.person == from);
        let done = |yes: bool| if yes { Taken::Saved } else { Taken::Ended };
        match says {
            Says::Connect { secret, card: signed, answer_with } => match card(&signed) {
                Some(card) => self.invited(&secret, card, answer_with),
                None => Taken::Ended,
            },
            Says::Welcome { stamp, card: signed, answer_with } => match card(&signed) {
                Some(card) => self.welcomed(stamp, card, answer_with),
                None => Taken::Ended,
            },
            Says::Card { stamp, card: signed } => match (card(&signed), self.connection(&from, &stamp)) {
                (Some(card), Some(connection)) => {
                    if card.number > connection.card.number {
                        connection.card = card;
                    }
                    Taken::Saved
                }
                _ => Taken::Ended,
            },
            Says::Join { secret, mac, answer_with } => self.new_mac(from, mac, &secret, answer_with),
            Says::List { stamp, number, people, answer_with } => {
                done(self.hears_from_main(from, &stamp, number, people, answer_with))
            }
            Says::Goodbye { stamp } => {
                let mac = self.mac_says_goodbye(from, &stamp);
                let before = self.book.connections.len();
                self.book.connections.retain(|c| c.card.person != from || c.my_stamp != stamp);
                let ended = self.book.connections.len() != before;
                if ended {
                    self.book.letters.retain(|letter| letter.to != from);
                }
                // Connected and ended again before we heard of either.
                let mut asked = self.book.waiting.iter_mut().filter(|w| w.person == from && w.my_stamp == stamp);
                let never = asked.next().map(|asked| asked.failed = Some(Taken::Ended)).is_some();
                done(mac || ended || never)
            }
        }
    }

    /// Somebody pressed a link of mine. Only this Mac decides, one after the other, so a link never
    /// lets in more than it's for, also when two press at once.
    fn invited(&mut self, secret: &str, card: Card, their_stamp: String) -> Taken {
        let from = card.person;
        let known = self.book.connections.iter().find(|c| c.card.person == from);
        if known.is_some_and(|c| c.their_stamp == their_stamp) {
            return Taken::Saved; // said twice
        }
        let now = self.now;
        let open = self.book.links.iter_mut().find(|i| i.secret == secret && i.works(now));
        let Some(link) = open.filter(|i| !i.refuses.contains(&from)) else { return Taken::Ended };
        // Whoever has a place already lost the answer, or left and comes back.
        if !link.joined.contains(&from) {
            if link.is_full() {
                return Taken::Used;
            }
            link.joined.push(from);
        }
        let (_, mine) = self.my_card();
        self.book.connections.retain(|c| c.card.person != from);
        self.book.letters.retain(|letter| letter.to != from);
        // Each may have pressed the other's. The stamp they got with mine stays good then.
        let asked = self.book.waiting.iter().position(|asked| asked.person == from);
        let my_stamp = asked.map_or_else(self::secret, |at| self.book.waiting.remove(at).my_stamp);
        let says = Says::Welcome { stamp: their_stamp.clone(), card: mine, answer_with: my_stamp.clone() };
        self.write(&from, main_mac(&card), says);
        self.book.connections.push(Connection { card, since: self.now, my_stamp, their_stamp });
        Taken::Saved
    }

    /// Whoever's link I pressed says that we're connected.
    fn welcomed(&mut self, my_stamp: String, card: Card, their_stamp: String) -> Taken {
        let from = card.person;
        if let Some(known) = self.connection(&from, &my_stamp) {
            if card.number > known.card.number {
                known.card = card;
            }
            known.their_stamp = their_stamp;
            return Taken::Saved;
        }
        let asked = |w: &Waiting| w.person == from && w.my_stamp == my_stamp && w.failed.is_none();
        let Some(at) = self.book.waiting.iter().position(asked) else { return Taken::Ended };
        let asked = self.book.waiting.remove(at);
        self.book.letters.retain(|letter| letter.to != from);
        let mac = main_mac(&card);
        self.book.connections.push(Connection { card, since: self.now, my_stamp, their_stamp: their_stamp.clone() });
        let (number, card) = self.my_card();
        if number != asked.card {
            self.write(&from, mac, Says::Card { stamp: their_stamp, card });
        }
        Taken::Saved
    }

    fn connection(&mut self, person: &Id, my_stamp: &str) -> Option<&mut Connection> {
        self.book.connections.iter_mut().find(|c| c.card.person == *person && c.my_stamp == my_stamp)
    }

    fn answered(&mut self, letter: &Letter, how: Taken) {
        let to = letter.to;
        match letter.kind {
            Kind::List if how == Taken::Saved => self.knows_us(&to),
            _ if how == Taken::Saved => {}
            Kind::Connect => {
                self.book.waiting.iter_mut().filter(|w| w.person == to).for_each(|w| w.failed = Some(how));
            }
            Kind::Join => self.book.joining.iter_mut().for_each(|w| w.failed = Some(how)),
            // They don't have this connection: they took their yes back, or lost their list.
            Kind::Welcome | Kind::Card => {
                self.book.connections.retain(|c| c.card.person != to);
                self.book.letters.retain(|letter| letter.to != to);
            }
            Kind::List => self.isnt_ours(&to),
            Kind::Goodbye => {}
        }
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
    /// The one to tell.
    mac: Id,
    secret: String,
    name: String,
}

impl LinkText {
    /// From the whole link, or only what's behind the `#`.
    fn parse(text: &str) -> Option<Self> {
        let text = text.trim();
        let text = text.rsplit_once('#').map_or(text, |(_, after)| after);
        let [kind @ (PERSON_LINK | MAC_LINK), person, mac, secret, name] = text.split('.').collect::<Vec<_>>()[..]
        else {
            return None;
        };
        let id = |text| <[u8; 32]>::try_from(BASE64.decode(text).ok()?).ok()?.try_into().ok();
        let name = tidy_name(&String::from_utf8(BASE64.decode(name).ok()?).ok()?)?;
        let good = secret.len() == 43 && secret.bytes().all(|b| b.is_ascii_alphanumeric() || b == b'-' || b == b'_');
        good.then_some(Self { kind: kind.into(), person: id(person)?, mac: id(mac)?, secret: secret.into(), name })
    }
}

/// Where a person's messages go: it's the first on their card.
fn main_mac(card: &Card) -> Id {
    card.macs[0].uses // checked: a card has one
}

fn secret() -> String {
    keyfile::generate()
}
