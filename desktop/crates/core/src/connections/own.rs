//! My other Macs (SPEC-connections: Your other Macs). Only the main Mac has my key: it invites
//! people, says on my card which Macs are mine, and tells the others who I'm connected with.
//! Each of those keeps its own key only to be written to.

use std::collections::{BTreeMap, BTreeSet};

use super::*;

/// A link for one more Mac works this long.
const LINK_LASTS: i64 = 10 * 60;
/// Of the text in one message, so that it can be carried.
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
}

impl Person {
    pub(super) fn of(card: &Card) -> Self {
        let macs = card.macs.iter().map(|mac| PersonsMac { lends: mac.lends, uses: mac.uses });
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

/// The link for one more Mac.
#[derive(Serialize, Deserialize)]
pub(super) struct Adding {
    secret: String,
    link: String,
    until: i64,
    used_by: Option<Id>,
}

/// On the main Mac: one of the others.
#[derive(Serialize, Deserialize)]
pub(super) struct OtherMac {
    person: Id,
    pub(super) mac: CardMac,
    my_stamp: String,
    their_stamp: String,
    told: BTreeMap<Id, Person>,
    /// It has heard from us, so it lets us in.
    knows_us: bool,
}

/// On every other Mac: whose it is, and what the main Mac said.
#[derive(Serialize, Deserialize)]
pub(super) struct Main {
    person: Id,
    /// The main Mac itself, from its link: it's let in before its first message says who it is.
    mac: Id,
    my_stamp: String,
    their_stamp: String,
    /// This Mac, so it isn't taken for one of the others.
    lends: Id,
    /// With the number of the message it's from: the highest one counts.
    people: BTreeMap<Id, (u64, Person)>,
}

impl Main {
    /// And whose it is.
    pub(super) fn mac(&self) -> (Id, Id) {
        (self.mac, self.person)
    }

    pub(super) fn myself(&self) -> Option<&Person> {
        self.people.get(&self.person).map(|(_, person)| person)
    }

    pub(super) fn connections(&self) -> impl Iterator<Item = &Person> {
        self.people.values().map(|(_, person)| person).filter(|p| p.id != self.person && !p.macs.is_empty())
    }
}

impl Connections {
    /// People are invited here, and Macs added and removed.
    pub fn is_main(&self) -> bool {
        self.book.locked().main.is_none()
    }

    /// Everybody I'm connected with.
    pub fn everyone(&self) -> Vec<Person> {
        self.book.locked().everyone()
    }

    /// Whose Macs mine are, on whichever of them.
    pub fn me_and_name(&self) -> Option<(Id, String)> {
        self.book.locked().myself(&self.called)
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
            if w.book.others.len() + 1 >= MOST_MACS {
                return Err(Problem::MacsFull);
            }
            let secret = secret();
            let link = w.link(MAC_LINK, &secret);
            w.book.adding = Some(Adding { secret, link, until: w.now + LINK_LASTS, used_by: None });
            Ok(())
        })
    }

    /// What comes after the address, and until when it works.
    pub fn mac_link(&self) -> Option<(String, i64)> {
        let book = self.book.locked();
        let adding = book.adding.as_ref().filter(|a| a.used_by.is_none() && a.until > (self.clock)())?;
        Some((adding.link.clone(), adding.until))
    }

    /// No link any more.
    pub fn stop_adding(&self) -> Result<(), Problem> {
        self.change(|w| {
            w.book.adding.take_if(|adding| adding.used_by.is_none());
            Ok(())
        })
    }

    pub fn remove_mac(&self, person: &Id) -> Result<(), Problem> {
        self.change(|w| {
            let Some(at) = w.book.others.iter().position(|o| o.person == *person) else { return Ok(()) };
            let gone = w.book.others.remove(at);
            w.book.letters.retain(|letter| letter.to != *person);
            w.write(person, gone.mac.uses, Says::Goodbye { stamp: gone.their_stamp });
            w.my_card();
            Ok(())
        })
    }

    // On the others.

    /// Makes this one of the Macs of whoever made the link. The connections it has of its own end once
    /// the main Mac has heard.
    pub fn join(&self, link: &str) -> Result<(), Problem> {
        let link = LinkText::parse(link).filter(|link| link.kind == MAC_LINK).ok_or(Problem::NotALink)?;
        self.change(|w| {
            w.on_the_main_mac()?;
            let LinkText { person, mac, secret, name, .. } = link;
            if person == w.me.person.id() {
                return Err(Problem::OwnMacLink);
            }
            w.stop_joining();
            let my_stamp = self::secret();
            let says = Says::Join { secret: secret.clone(), mac: w.me.mac_of(&person), answer_with: my_stamp.clone() };
            w.write(&person, mac, says);
            w.book.joining = Some(Waiting { person, name, failed: None, mac, secret, my_stamp, card: 0 });
            Ok(())
        })
    }

    /// The main Mac that hasn't answered yet.
    pub fn joining(&self) -> Option<Waiting> {
        self.book.locked().joining.clone()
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
            let Some(main) = w.book.main.take() else { return Ok(()) };
            w.book.letters.retain(|letter| letter.to != main.person);
            w.write(&main.person, main.mac, Says::Goodbye { stamp: main.their_stamp });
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
                others.map(|mac| PersonsMac { lends: mac.lends, uses: mac.uses }).collect()
            }
        }
    }

    /// Whose Macs `my_others` are, and my name.
    pub(super) fn myself(&self, called: &str) -> Option<(Id, String)> {
        match &self.main {
            Some(main) => main.myself().map(|me| (me.id, me.name.clone())),
            None => Some((self.me?, self.my_name(called))),
        }
    }
}

impl Writer<'_> {
    pub(super) fn on_the_main_mac(&self) -> Result<(), Problem> {
        if self.book.main.is_some() { Err(Problem::NotMain) } else { Ok(()) }
    }

    fn stop_joining(&mut self) {
        if self.book.joining.take().is_some() {
            self.book.letters.retain(|letter| letter.kind != Kind::Join);
        }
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
            if !all.iter().any(is_news) {
                continue;
            }
            // What it hasn't got yet is out of date, so it gets everything instead.
            let unread = self.book.letters.iter().any(|letter| letter.to == to);
            let news: Vec<_> = all.iter().filter(|p| unread || is_news(p)).cloned().collect();
            let (mac, stamp, answer_with) = (other.mac.uses, other.their_stamp.clone(), other.my_stamp.clone());
            let asks = !other.knows_us;
            self.book.letters.retain(|letter| letter.to != to);
            self.book.list_number = (self.now.max(0) as u64).max(self.book.list_number + 1);
            let number = self.book.list_number;
            for people in in_pieces(news) {
                let (stamp, answer_with) = (stamp.clone(), answer_with.clone());
                self.write(&to, mac, Says::List { stamp, number, people, answer_with });
                self.book.letters.last_mut().expect("just written").asks = asks;
            }
            self.book.others[at].told = all.into_iter().map(|person| (person.id, person)).collect();
        }
    }

    /// One of my other Macs took the list. From now on it lets us in.
    pub(super) fn knows_us(&mut self, person: &Id) {
        self.book.others.iter_mut().filter(|other| other.person == *person).for_each(|other| other.knows_us = true);
        self.book.letters.iter_mut().filter(|l| l.to == *person && l.kind == Kind::List).for_each(|l| l.asks = false);
    }

    /// One of my other Macs says that it isn't.
    pub(super) fn isnt_ours(&mut self, person: &Id) {
        self.book.others.retain(|other| other.person != *person);
        self.book.letters.retain(|letter| letter.to != *person);
        self.my_card();
    }

    /// Somebody opened the link for another Mac: whoever does is me.
    pub(super) fn new_mac(&mut self, from: Id, mac: CardMac, secret: &str, their_stamp: String) -> Taken {
        let known = self.book.others.iter().position(|other| other.person == from);
        if known.is_some_and(|at| self.book.others[at].their_stamp == their_stamp) {
            return Taken::Saved; // said twice
        }
        let now = self.now;
        let Some(adding) = self.book.adding.as_ref().filter(|a| a.secret == *secret && a.until > now) else {
            return Taken::Ended;
        };
        if adding.used_by.is_some_and(|by| by != from || known.is_none()) {
            return Taken::Used;
        }
        let rest = self.book.others.iter().filter(|other| other.person != from).map(|other| &other.mac);
        let ids: Vec<_> = rest.chain([&self.me.mac]).flat_map(|mac| [mac.lends, mac.uses]).collect();
        let taken = ids.contains(&mac.lends) || ids.contains(&mac.uses) || mac.lends == mac.uses;
        if taken || !mac.belongs_to(&self.me.person.id()) || (known.is_none() && ids.len() / 2 >= MOST_MACS) {
            return Taken::Ended;
        }
        self.book.adding.iter_mut().for_each(|adding| adding.used_by = Some(from));
        // Until now it may have been somebody of its own, whom I was connected with.
        self.book.connections.retain(|c| c.card.person != from);
        self.book.letters.retain(|letter| letter.to != from);
        self.book.others.retain(|other| other.person != from);
        self.book.others.push(OtherMac {
            person: from,
            mac,
            my_stamp: self::secret(),
            their_stamp,
            told: BTreeMap::new(),
            knows_us: false,
        });
        self.my_card();
        Taken::Saved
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
        true
    }

    /// The main Mac agreed. What this Mac had of its own ends.
    fn becomes_one_of(&mut self, person: Id) {
        let Some(asked) = self.book.joining.take() else { return };
        self.book.letters.retain(|letter| letter.kind == Kind::Goodbye && letter.to != person);
        for Connection { card, their_stamp: stamp, .. } in std::mem::take(&mut self.book.connections) {
            if card.person != person {
                self.write(&card.person, main_mac(&card), Says::Goodbye { stamp });
            }
        }
        for OtherMac { person, mac, their_stamp: stamp, .. } in std::mem::take(&mut self.book.others) {
            self.write(&person, mac.uses, Says::Goodbye { stamp });
        }
        self.book.invitations.clear();
        self.book.waiting.clear();
        (self.book.adding, self.book.card) = (None, None);
        self.book.name.get_or_insert(asked.name);
        self.book.main = Some(Main {
            person,
            mac: asked.mac,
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
            self.my_card();
            return true;
        }
        let ended = |person: Id, my_stamp: &str| person == from && my_stamp == stamp;
        if self.book.main.take_if(|main| ended(main.person, &main.my_stamp)).is_some() {
            self.book.letters.retain(|letter| letter.to != from);
            return true;
        }
        let mut joining = self.book.joining.iter_mut().filter(|asked| ended(asked.person, &asked.my_stamp));
        joining.next().map(|asked| asked.failed = Some(Taken::Ended)).is_some()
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
