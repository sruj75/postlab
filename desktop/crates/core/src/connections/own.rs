//! My other Macs (SPEC-connections: Your other Macs). Only the main Mac has my key: it answers
//! requests, says on my card which Macs are mine, and tells the others who I'm connected with.
//! Each of those keeps its own key only to be written to.

use std::collections::{BTreeMap, BTreeSet};

use super::*;

/// A link for one more Mac works this long.
const LINK_LASTS: i64 = 10 * 60;
/// Of the text in one message, so it fits in a mailbox.
const MOST_IN_ONE: usize = 3300;

/// Somebody and their Macs, as far as a run needs to know.
#[derive(Clone, Debug, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Person {
    pub id: Id,
    pub name: String,
    /// None: we aren't connected any more.
    pub macs: Vec<PersonsMac>,
}

#[derive(Clone, Debug, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct PersonsMac {
    pub lends: Id,
    pub uses: Id,
    pub lending: bool,
}

impl Person {
    pub(super) fn of(card: &Card) -> Self {
        let macs = card.macs.iter().map(|mac| PersonsMac { lends: mac.lends, uses: mac.uses, lending: mac.lending });
        Self { id: card.person, name: card.name.clone(), macs: macs.collect() }
    }

    fn gone(id: Id) -> Self {
        Self { id, name: String::new(), macs: vec![] }
    }
}

/// One of my Macs other than this one.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct MyMac {
    /// What to call it by here. None for the main Mac, and on every Mac but that one.
    pub person: Option<Id>,
    pub lends: Id,
}

/// The link for one more Mac was made.
#[derive(Serialize, Deserialize)]
pub(super) struct Adding {
    pub(super) pass: String,
    until: i64,
}

/// A Mac that opened it, and waits for a yes.
#[derive(Clone, Debug, PartialEq, Serialize, Deserialize)]
pub struct NewMac {
    pub person: Id,
    /// The same on both Macs.
    pub number: String,
    sent: i64,
    mac: CardMac,
    their_stamp: String,
}

/// On the main Mac: one of the others.
#[derive(Serialize, Deserialize)]
pub(super) struct OtherMac {
    person: Id,
    pub(super) mac: CardMac,
    pub(super) my_stamp: String,
    their_stamp: String,
    /// When it last said whether it lends: what it said before that doesn't count.
    heard: i64,
    told: BTreeMap<Id, Person>,
    /// Something it was told ran out before it was read.
    again: bool,
}

/// On every other Mac: whose it is, and what the main Mac said.
#[derive(Serialize, Deserialize)]
pub(super) struct Main {
    person: Id,
    pub(super) my_stamp: String,
    their_stamp: String,
    /// This Mac, so it isn't taken for one of the others.
    lends: Id,
    /// With the number of the message it's from: the highest one counts.
    people: BTreeMap<Id, (u64, Person)>,
}

impl Main {
    pub(super) fn myself(&self) -> Option<&Person> {
        self.people.get(&self.person).map(|(_, person)| person)
    }

    pub(super) fn connections(&self) -> impl Iterator<Item = &Person> {
        self.people.values().map(|(_, person)| person).filter(|p| p.id != self.person && !p.macs.is_empty())
    }
}

impl Connections {
    /// Requests are answered here, and Macs added and removed.
    pub fn is_main(&self) -> bool {
        self.book.locked().main.is_none()
    }

    /// Everybody I'm connected with.
    pub fn everyone(&self) -> Vec<Person> {
        self.book.locked().everyone()
    }

    /// Whose Macs mine are, on whichever of them.
    pub fn me_and_name(&self) -> Option<(Id, String)> {
        self.book.locked().myself()
    }

    pub fn my_macs(&self) -> Vec<MyMac> {
        let book = self.book.locked();
        match &book.main {
            Some(_) => book.my_others().iter().map(|mac| MyMac { person: None, lends: mac.lends }).collect(),
            None => book.others.iter().map(|o| MyMac { person: Some(o.person), lends: o.mac.lends }).collect(),
        }
    }

    // On the main Mac.

    /// Makes a link for one more Mac. The one before it stops working.
    pub fn add_mac(&self) -> Result<(), Problem> {
        self.change(|w| {
            w.on_the_main_mac()?;
            w.my_card()?; // there's a name
            if w.book.others.len() + 1 >= MOST_MACS {
                return Err(Problem::MacsFull);
            }
            w.book.adding = Some(Adding { pass: secret(), until: w.now + LINK_LASTS });
            w.book.new_mac = None;
            Ok(())
        })
    }

    /// That link, like `known_link`, and until when it works.
    pub fn mac_link(&self) -> Option<(String, i64)> {
        let me = self.me.try_lock().ok()?.as_ref()?.person.id();
        let book = self.book.locked();
        let adding = book.adding.as_ref().filter(|adding| adding.until > (self.clock)() && book.me == Some(me))?;
        Some((link_text(MAC_LINK, &me, &adding.pass, book.name.as_ref()?), adding.until))
    }

    pub fn new_mac(&self) -> Option<NewMac> {
        self.book.locked().new_mac.clone().filter(|mac| mac.sent > (self.clock)() - DAY)
    }

    /// No link, and no to whichever Mac opened it. It isn't told.
    pub fn stop_adding(&self) -> Result<(), Problem> {
        self.change(|w| {
            (w.book.adding, w.book.new_mac) = (None, None);
            Ok(())
        })
    }

    /// The numbers are the same, so it's mine.
    pub fn confirm_mac(&self, person: &Id) -> Result<(), Problem> {
        let known = self.new_mac().is_some_and(|mac| mac.person == *person);
        self.change(|w| {
            w.on_the_main_mac()?;
            let mac = w.book.new_mac.take_if(|_| known).ok_or(Problem::NoRequest)?;
            // Until now it may have been somebody of its own, whom I was connected with.
            w.book.connections.retain(|c| c.card.person != *person);
            w.book.requests.retain(|r| r.card.person != *person);
            w.book.others.push(OtherMac {
                person: *person,
                mac: mac.mac,
                my_stamp: secret(),
                their_stamp: mac.their_stamp,
                heard: 0,
                told: BTreeMap::new(),
                again: false,
            });
            w.my_card().map(drop)
        })
    }

    pub fn remove_mac(&self, person: &Id) -> Result<(), Problem> {
        self.change(|w| {
            let Some(at) = w.book.others.iter().position(|o| o.person == *person) else { return Ok(()) };
            let gone = w.book.others.remove(at);
            w.book.letters.retain(|letter| letter.to != *person);
            let says = Says::Goodbye { stamp: gone.their_stamp.clone() };
            w.write(person, vec![gone.mac.lends], gone.their_stamp, says);
            w.my_card().map(drop)
        })
    }

    // On the others.

    /// Asks the main Mac, whose link this is, to take this one. It ends the connections this Mac has
    /// of its own, but only once the main Mac agrees.
    pub fn join(&self, link: &str) -> Result<(), Problem> {
        let link = LinkText::parse(link).filter(|link| link.kind == MAC_LINK).ok_or(Problem::NotALink)?;
        let number = shared_number(&self.me()?.person.id(), &link.person);
        self.change(|w| {
            w.on_the_main_mac()?;
            if link.person == w.me.person.id() {
                return Err(Problem::OwnMacLink);
            }
            w.stop_joining();
            let mut mac = w.me.mac_of(&link.person);
            mac.lending = !w.book.not_lending;
            let my_stamp = secret();
            let says = Says::Join { mac, link: link.pass.clone(), answer_with: my_stamp.clone() };
            w.write(&link.person, vec![], link.pass, says);
            let (person, name, sent) = (link.person, link.name, w.now);
            w.book.joining = Some(Waiting { person, name, sent, number, ended: false, my_stamp, card: 0 });
            Ok(())
        })
    }

    /// The main Mac that hasn't agreed yet.
    pub fn joining(&self) -> Option<Waiting> {
        self.book.locked().joining.clone().filter(|asked| asked.sent > (self.clock)() - DAY)
    }

    pub fn stop_joining(&self) -> Result<(), Problem> {
        self.change(|w| {
            w.stop_joining();
            Ok(())
        })
    }

    /// This Mac is on its own again.
    pub fn leave(&self) -> Result<(), Problem> {
        self.change(|w| {
            let macs = w.book.main_macs();
            let Some(main) = w.book.main.take() else { return Ok(()) };
            w.book.letters.retain(|letter| letter.to != main.person);
            let stamp = main.their_stamp;
            w.write(&main.person, macs, stamp.clone(), Says::Goodbye { stamp });
            Ok(())
        })
    }
}

impl Me {
    /// This Mac as one of somebody's: it signs that it's theirs.
    fn mac_of(&self, person: &Id) -> CardMac {
        CardMac::new(person, &self.lends, &self.uses)
    }
}

impl Book {
    pub(super) fn everyone(&self) -> Vec<Person> {
        match &self.main {
            Some(main) => main.connections().cloned().collect(),
            None => self.connections.iter().map(|c| Person::of(&c.card)).collect(),
        }
    }

    /// Mine, without this one.
    pub(super) fn my_others(&self) -> Vec<PersonsMac> {
        match &self.main {
            Some(main) => {
                let mine = main.myself().map(|me| me.macs.clone()).unwrap_or_default();
                mine.into_iter().filter(|mac| mac.lends != main.lends).collect()
            }
            None => {
                let others = self.others.iter().map(|other| &other.mac);
                others.map(|mac| PersonsMac { lends: mac.lends, uses: mac.uses, lending: mac.lending }).collect()
            }
        }
    }

    /// Whose Macs `my_others` are, and my name.
    pub(super) fn myself(&self) -> Option<(Id, String)> {
        match &self.main {
            Some(main) => main.myself().map(|me| (me.id, me.name.clone())),
            None => Some((self.me?, self.name.clone()?)),
        }
    }

    /// Where a message to the main Mac can be brought: it's the first on my card.
    fn main_macs(&self) -> Vec<Id> {
        let myself = self.main.as_ref().and_then(Main::myself);
        myself.and_then(|me| me.macs.first()).map(|mac| mac.lends).into_iter().collect()
    }

    /// What lets my Macs into each other's mailboxes.
    pub(super) fn my_macs_stamps(&self, now: i64) -> Vec<&String> {
        let adding = self.adding.as_ref().filter(|adding| adding.until > now).map(|adding| &adding.pass);
        let joining = self.joining.as_ref().map(|asked| &asked.my_stamp);
        let main = self.main.as_ref().map(|main| &main.my_stamp);
        self.others.iter().map(|other| &other.my_stamp).chain(adding).chain(joining).chain(main).collect()
    }
}

impl Writer<'_> {
    pub(super) fn on_the_main_mac(&self) -> Result<(), Problem> {
        if self.book.main.is_some() { Err(Problem::NotMain) } else { Ok(()) }
    }

    fn stop_joining(&mut self) {
        if let Some(asked) = self.book.joining.take() {
            self.book.letters.retain(|letter| !letter.asks || letter.to != asked.person);
        }
    }

    /// Tells the main Mac, since that writes my card.
    pub(super) fn tell_lending(&mut self) {
        let (macs, lending) = (self.book.main_macs(), !self.book.not_lending);
        let Some(main) = &self.book.main else { return };
        let (person, stamp) = (main.person, main.their_stamp.clone());
        self.book.letters.retain(|letter| letter.to != person); // only the latest matters
        self.write(&person, macs, stamp.clone(), Says::Lending { stamp, lending });
    }

    /// Whatever changed, my other Macs hear of it: who's on the list, and which Macs they have.
    pub(super) fn tell_my_macs(&mut self) {
        let Some(card) = self.book.card.as_ref().filter(|_| !self.book.others.is_empty()) else { return };
        let everyone = self.book.connections.iter().map(|c| Person::of(&c.card)).chain([Person::of(card)]);
        let now: BTreeMap<_, _> = everyone.map(|person| (person.id, person)).collect();
        for at in 0..self.book.others.len() {
            let other = &self.book.others[at];
            let to = other.person;
            let all: BTreeSet<_> = now.keys().chain(other.told.keys()).copied().collect();
            let all: Vec<_> =
                all.into_iter().map(|id| now.get(&id).cloned().unwrap_or_else(|| Person::gone(id))).collect();
            let is_news = |person: &Person| other.told.get(&person.id) != Some(person);
            if !other.again && !all.iter().any(is_news) {
                continue;
            }
            // What it hasn't got yet is out of date, so it gets everything instead.
            let unread = self.book.letters.iter().any(|letter| letter.to == to);
            let news: Vec<_> = all.iter().filter(|p| other.again || unread || is_news(p)).cloned().collect();
            let (macs, stamp, answer_with) = (vec![other.mac.lends], other.their_stamp.clone(), other.my_stamp.clone());
            self.book.letters.retain(|letter| letter.to != to);
            self.book.list_number = (self.now.max(0) as u64).max(self.book.list_number + 1);
            let number = self.book.list_number;
            for people in in_pieces(news) {
                let (stamp, answer_with) = (stamp.clone(), answer_with.clone());
                let says = Says::List { stamp: stamp.clone(), number, people, answer_with };
                self.write(&to, macs.clone(), stamp, says);
            }
            let other = &mut self.book.others[at];
            other.told = all.into_iter().map(|person| (person.id, person)).collect();
            other.again = false;
        }
    }

    /// Letters that ran out: whoever they were for has to hear it again.
    pub(super) fn tell_again(&mut self, since: i64) {
        let Book { letters, others, .. } = &mut *self.book;
        let missed = |other: &OtherMac| letters.iter().any(|l| l.written < since && l.to == other.person);
        others.iter_mut().filter(|other| missed(other)).for_each(|other| other.again = true);
    }

    pub(super) fn new_mac_asks(
        &mut self,
        from: Id,
        mac: CardMac,
        link: &str,
        their_stamp: String,
        number: String,
    ) -> bool {
        let good = self.book.adding.as_ref().is_some_and(|adding| adding.pass == *link && adding.until > self.now);
        let mine = || self.book.others.iter().map(|other| &other.mac).chain([&self.me.mac]);
        let known = |id: Id| mine().any(|mac| mac.lends == id || mac.uses == id);
        if !good
            || !mac.belongs_to(&self.me.person.id())
            || known(mac.lends)
            || known(mac.uses)
            || mac.lends == mac.uses
        {
            return false;
        }
        self.book.adding = None; // it works once
        self.book.new_mac = Some(NewMac { person: from, number, sent: self.now, mac, their_stamp });
        true
    }

    pub(super) fn other_mac_lends(&mut self, from: Id, stamp: &str, sent: i64, lending: bool) -> bool {
        let found = self.book.others.iter_mut().find(|other| other.person == from && other.my_stamp == stamp);
        let Some(other) = found.filter(|other| sent >= other.heard) else { return false };
        (other.heard, other.mac.lending) = (sent, lending);
        self.my_card().is_ok()
    }

    pub(super) fn hears_from_main(
        &mut self,
        from: Id,
        stamp: &str,
        number: u64,
        people: Vec<Person>,
        answer_with: String,
    ) -> bool {
        let joins = self.book.joining.as_ref().is_some_and(|asked| asked.person == from && asked.my_stamp == *stamp);
        if joins {
            self.becomes_one_of(from);
        }
        let Some(main) = self.book.main.as_mut().filter(|main| main.person == from && main.my_stamp == *stamp) else {
            return false;
        };
        main.their_stamp = answer_with;
        for person in people {
            if main.people.get(&person.id).is_none_or(|(known, _)| *known < number) {
                main.people.insert(person.id, (number, person));
            }
        }
        if joins {
            self.tell_lending(); // it may have changed since this Mac asked
        }
        true
    }

    /// The main Mac agreed. What this Mac had of its own ends.
    fn becomes_one_of(&mut self, person: Id) {
        let Some(asked) = self.book.joining.take() else { return };
        self.book.letters.retain(|letter| !letter.asks && letter.to != person);
        for Connection { card, their_stamp: stamp, .. } in std::mem::take(&mut self.book.connections) {
            if card.person != person {
                self.write(&card.person, lends(&card), stamp.clone(), Says::Goodbye { stamp });
            }
        }
        for OtherMac { person, mac, their_stamp: stamp, .. } in std::mem::take(&mut self.book.others) {
            self.write(&person, vec![mac.lends], stamp.clone(), Says::Goodbye { stamp });
        }
        self.book.requests.clear();
        self.book.waiting.clear();
        (self.book.adding, self.book.new_mac, self.book.card) = (None, None, None);
        self.book.link = secret(); // the old one connects nobody now
        self.book.name.get_or_insert(asked.name);
        self.book.main = Some(Main {
            person,
            my_stamp: asked.my_stamp,
            their_stamp: String::new(),
            lends: self.me.mac.lends,
            people: BTreeMap::new(),
        });
    }

    /// Whichever of my Macs said it: that one isn't mine any more, or this one isn't theirs.
    pub(super) fn mac_says_goodbye(&mut self, from: Id, stamp: &str) -> bool {
        let before = self.book.others.len();
        self.book.others.retain(|other| other.person != from || other.my_stamp != *stamp);
        if self.book.others.len() != before {
            return self.my_card().is_ok();
        }
        let ended = |person: Id, my_stamp: &str| person == from && my_stamp == stamp;
        if self.book.main.take_if(|main| ended(main.person, &main.my_stamp)).is_some() {
            self.book.letters.retain(|letter| letter.to != from);
            return true;
        }
        self.book.joining.take_if(|asked| ended(asked.person, &asked.my_stamp)).is_some()
    }
}

/// As few messages as it takes.
fn in_pieces(people: Vec<Person>) -> Vec<Vec<Person>> {
    let mut pieces: Vec<Vec<Person>> = vec![];
    let mut room = 0;
    for person in people {
        let size = serde_json::to_string(&person).map_or(MOST_IN_ONE, |text| text.len() + 1);
        if size > room {
            pieces.push(vec![]);
            room = MOST_IN_ONE;
        }
        room = room.saturating_sub(size);
        pieces.last_mut().expect("just made").push(person);
    }
    pieces
}
