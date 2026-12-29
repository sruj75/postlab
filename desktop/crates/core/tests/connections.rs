//! Asking, accepting and ending, between Connections that only get each other's sealed letters.

mod common;

use std::collections::BTreeSet;
use std::sync::Arc;
use std::sync::atomic::{AtomicI64, Ordering};

use common::*;
use postlab_core::card::{Card, CardMac, MOST_MACS, tidy_name};
use postlab_core::connections::{Asked, Clock, Connections, Letter, MOST_CONNECTIONS, Problem};
use postlab_core::identity::{Id, Key, Signed};
use postlab_core::keyfile;
use postlab_core::secrets::{MemorySecrets, Secrets};
use sha2::{Digest, Sha256};

const DAY: i64 = 24 * 3600;

struct Person {
    list: Connections,
    keys: Arc<MemorySecrets>,
}

#[derive(Clone)]
struct World(Arc<AtomicI64>);

impl World {
    fn new() -> Self {
        Self(Arc::new(AtomicI64::new(1_800_000_000)))
    }

    fn clock(&self) -> Clock {
        let now = self.0.clone();
        Arc::new(move || now.load(Ordering::Relaxed))
    }

    fn pass(&self, seconds: i64) {
        self.0.fetch_add(seconds, Ordering::Relaxed);
    }

    fn person(&self, name: &str) -> Person {
        let keys = Arc::new(MemorySecrets::default());
        let list = Connections::open(None, keys.clone(), self.clock(), unwatched());
        list.set_name(name).unwrap();
        Person { list, keys }
    }
}

impl Person {
    fn id(&self) -> Id {
        self.list.mailbox().unwrap().unwrap().id()
    }

    fn key(&self, account: &str) -> Key {
        Key::of(&self.keys.get(account).unwrap().unwrap()).unwrap()
    }

    fn link(&self) -> String {
        format!("https://example.test/connect#{}", self.list.link().unwrap())
    }

    /// What the service would let in.
    fn lets_in(&self, letter: &Letter) -> bool {
        let mailbox = self.list.mailbox().unwrap().unwrap();
        let hash: String = Sha256::digest(&letter.pass).iter().map(|b| format!("{b:02x}")).collect();
        letter.to == mailbox.id() && (hash == mailbox.link || mailbox.stamps.contains(&hash))
    }

    /// Everything written to `other` is brought there. Gives what was brought.
    fn send(&self, other: &Person) -> Vec<Letter> {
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

    fn knows(&self, other: &Person) -> bool {
        let mac = other.key("link-identity").id();
        let known = self.list.connections().iter().any(|c| c.card.person == other.id());
        assert_eq!(known, self.list.people().get(&mac) == Some(&other.id()));
        known
    }
}

fn connect(one: &Person, two: &Person) {
    assert_eq!(one.list.ask(&two.link()), Ok(Asked::Waiting));
    one.send(two);
    two.list.accept(&one.id()).unwrap();
    two.send(one);
    assert!(one.knows(two) && two.knows(one));
}

#[test]
fn one_asks_the_other_accepts() {
    let world = World::new();
    let (you, rahul) = (world.person("Srujan"), world.person("  Rahul   K "));
    let (person, name) = Connections::read_link(&you.link()).unwrap();
    assert_eq!((person, name.as_str()), (you.id(), "Srujan"));
    assert_eq!(rahul.list.ask(&you.link()), Ok(Asked::Waiting));
    rahul.send(&you);
    let request = &you.list.requests()[0];
    assert_eq!((request.card.name.as_str(), request.card.person), ("Rahul K", rahul.id()));
    let number = &rahul.list.waiting()[0].number;
    assert!(request.number == *number && number.len() == 7, "{number}");
    assert!(!you.knows(&rahul) && !rahul.knows(&you)); // nothing without an Accept
    you.list.accept(&rahul.id()).unwrap();
    assert!(you.knows(&rahul) && you.list.requests().is_empty());
    you.send(&rahul);
    assert!(rahul.knows(&you) && rahul.list.waiting().is_empty());
    assert_eq!(rahul.list.connections()[0].card.name, "Srujan");
    assert_eq!(rahul.list.ask(&you.link()), Ok(Asked::Connected));
    assert!(rahul.list.letters().is_empty() && you.list.letters().is_empty());
}

#[test]
fn two_who_ask_each_other_are_connected_at_once_in_any_order() {
    for order in 0..3 {
        let world = World::new();
        let (a, b) = (world.person("A"), world.person("B"));
        a.list.ask(&b.link()).unwrap();
        b.list.ask(&a.link()).unwrap();
        let (to_b, to_a) = (a.list.letters(), b.list.letters());
        if order == 0 {
            b.list.receive(&to_b[0].bytes()).unwrap();
            a.list.receive(&to_a[0].bytes()).unwrap();
        } else {
            a.list.receive(&to_a[0].bytes()).unwrap();
            assert!(a.knows(&b));
            let mut letters = a.list.letters(); // the request, then the acceptance of theirs
            assert_eq!(letters.len(), 2);
            if order == 2 {
                letters.reverse();
            }
            letters.iter().for_each(|letter| assert!(b.list.receive(&letter.bytes()).unwrap() || order > 0));
        }
        assert!(a.knows(&b) && b.knows(&a), "order {order}");
        assert!(a.list.requests().is_empty() && b.list.requests().is_empty(), "order {order}");
        a.list.letters().iter().for_each(|letter| a.list.letter_done(letter, false));
        b.list.letters().iter().for_each(|letter| b.list.letter_done(letter, false));
        a.list.disconnect(&b.id()).unwrap(); // and each has the other's stamp
        assert!(b.lets_in(&a.list.letters()[0]));
        a.send(&b);
        assert!(!b.knows(&a), "order {order}");
    }
}

#[test]
fn opening_the_link_of_someone_who_asked_accepts_them() {
    let world = World::new();
    let (a, b) = (world.person("A"), world.person("B"));
    a.list.ask(&b.link()).unwrap();
    a.send(&b);
    assert_eq!(b.list.ask(&a.link()), Ok(Asked::Connected));
    b.send(&a);
    assert!(a.knows(&b) && b.knows(&a));
}

#[test]
fn declining_isnt_told_and_the_same_request_never_comes_back() {
    let world = World::new();
    let (you, rahul) = (world.person("You"), world.person("Rahul"));
    rahul.list.ask(&you.link()).unwrap();
    let sent = rahul.send(&you);
    you.list.decline(&rahul.id()).unwrap();
    assert!(you.list.letters().is_empty() && rahul.list.waiting().len() == 1);
    assert!(!you.list.receive(&sent[0].bytes()).unwrap());
    assert!(you.list.requests().is_empty());
    assert_eq!(you.list.accept(&rahul.id()), Err(Problem::NoRequest));
    rahul.list.ask(&you.link()).unwrap(); // but they may ask again
    rahul.send(&you);
    assert_eq!(you.list.requests().len(), 1);
}

#[test]
fn disconnecting_ends_it_on_both_sides_and_old_messages_dont_bring_it_back() {
    let world = World::new();
    let (you, rahul) = (world.person("You"), world.person("Rahul"));
    rahul.list.ask(&you.link()).unwrap();
    let mut old = rahul.send(&you);
    you.list.accept(&rahul.id()).unwrap();
    let accepted = you.send(&rahul);
    you.list.disconnect(&rahul.id()).unwrap();
    assert!(!you.knows(&rahul)); // at once, whatever happens to the message
    let goodbye = you.send(&rahul);
    assert!(goodbye.len() == 1 && !rahul.knows(&you));
    old.iter().for_each(|letter| assert!(!you.list.receive(&letter.bytes()).unwrap()));
    accepted.iter().for_each(|letter| assert!(!rahul.list.receive(&letter.bytes()).unwrap()));
    assert!(you.list.requests().is_empty() && !rahul.knows(&you) && !you.knows(&rahul));
    connect(&you, &rahul); // again, the other way round
    old = goodbye;
    old.iter().for_each(|letter| assert!(!rahul.list.receive(&letter.bytes()).unwrap()));
    assert!(rahul.knows(&you));
}

#[test]
fn both_disconnecting_at_once_is_fine() {
    let world = World::new();
    let (a, b) = (world.person("A"), world.person("B"));
    connect(&a, &b);
    a.list.disconnect(&b.id()).unwrap();
    b.list.disconnect(&a.id()).unwrap();
    a.send(&b);
    b.send(&a);
    assert!(!a.knows(&b) && !b.knows(&a) && a.list.letters().is_empty() && b.list.letters().is_empty());
}

#[test]
fn a_goodbye_that_overtakes_the_acceptance_wins() {
    let world = World::new();
    let (you, rahul) = (world.person("You"), world.person("Rahul"));
    rahul.list.ask(&you.link()).unwrap();
    rahul.send(&you);
    you.list.accept(&rahul.id()).unwrap();
    let accepted = you.list.letters();
    you.list.disconnect(&rahul.id()).unwrap();
    you.send(&rahul);
    rahul.list.receive(&accepted[0].bytes()).unwrap();
    assert!(!rahul.knows(&you) && rahul.list.waiting().is_empty());
}

#[test]
fn someone_who_lost_their_list_has_to_be_accepted_again() {
    let world = World::new();
    let (you, rahul) = (world.person("You"), world.person("Rahul"));
    connect(&rahul, &you);
    let fresh = Connections::open(None, rahul.keys.clone(), world.clock(), unwatched());
    fresh.set_name("Rahul").unwrap();
    fresh.ask(&you.link()).unwrap();
    you.list.receive(&fresh.letters()[0].bytes()).unwrap();
    assert!(!you.knows(&rahul) && you.list.requests().len() == 1);
}

#[test]
fn a_new_link_ends_the_old_one_and_drops_requests_but_not_connections() {
    let world = World::new();
    let (you, rahul, priya) = (world.person("You"), world.person("Rahul"), world.person("Priya"));
    connect(&rahul, &you);
    let old = you.link();
    priya.list.ask(&old).unwrap();
    let late = priya.list.letters();
    priya.send(&you);
    assert_eq!(you.list.requests().len(), 1);
    you.list.new_link().unwrap();
    assert!(you.list.requests().is_empty() && you.knows(&rahul) && you.link() != old);
    assert!(!you.list.receive(&late[0].bytes()).unwrap());
    let sam = world.person("Sam");
    sam.list.ask(&old).unwrap();
    let refused = sam.send(&you); // a service that lets it in anyway changes nothing
    assert!(!you.list.receive(&refused[0].bytes()).unwrap() && you.list.requests().is_empty());
    assert!(sam.list.waiting()[0].ended);
    sam.list.ask(&you.link()).unwrap();
    assert!(!sam.list.waiting()[0].ended);
}

#[test]
fn links_that_dont_work() {
    let world = World::new();
    let you = world.person("You");
    let link = you.link();
    let bare = link.split_once('#').unwrap().1;
    assert!(Connections::read_link(bare).is_ok() && Connections::read_link(&format!("  {link}\n")).is_ok());
    assert_eq!(you.list.ask(&link), Err(Problem::OwnLink));
    let damaged = [link[..link.len() - 30].to_string(), format!("{link}.x"), String::new(), "hello".into()];
    let zeros = format!("1.{}.{}.WW91", "A".repeat(43), "a".repeat(43)); // no such ID
    for text in damaged.iter().chain([&zeros, &link.replace("#1.", "#2.")]) {
        assert_eq!(you.list.ask(text), Err(Problem::NotALink), "{text}");
    }
    let nobody = Connections::open(None, Arc::new(MemorySecrets::default()), world.clock(), unwatched());
    assert_eq!((nobody.link(), nobody.ask(&link)), (Err(Problem::NoName), Err(Problem::NoName)));
    assert!(nobody.mailbox().unwrap().is_none());
}

#[test]
fn a_dishonest_service_connects_nobody() {
    let world = World::new();
    let (you, rahul, mallory) = (world.person("You"), world.person("Rahul"), world.person("Mallory"));
    rahul.list.ask(&you.link()).unwrap();
    let request = rahul.list.letters().remove(0);
    let mut changed = request.bytes();
    changed[60] ^= 1;
    assert!(!you.list.receive(&changed).unwrap() && !you.list.receive(b"hello").unwrap());
    assert!(!mallory.list.receive(&request.bytes()).unwrap()); // can't be opened, so not passed on either
    for _ in 0..3 {
        you.list.receive(&request.bytes()).unwrap(); // repeated: one request
    }
    assert_eq!(you.list.requests().len(), 1);
    // Mallory, whom Rahul asked as well, can't answer for you, nor use what Rahul wrote.
    rahul.list.ask(&mallory.link()).unwrap();
    rahul.send(&mallory);
    mallory.list.accept(&rahul.id()).unwrap();
    for letter in mallory.list.letters() {
        assert!(!you.list.receive(&letter.bytes()).unwrap());
    }
    mallory.send(&rahul);
    assert!(rahul.knows(&mallory) && !rahul.knows(&you) && !you.knows(&rahul) && !you.knows(&mallory));
    assert_eq!(rahul.list.waiting().len(), 1);
}

#[test]
fn a_request_waits_thirty_days() {
    let world = World::new();
    let (you, rahul, priya) = (world.person("You"), world.person("Rahul"), world.person("Priya"));
    rahul.list.ask(&you.link()).unwrap();
    priya.list.ask(&you.link()).unwrap();
    let late = rahul.list.letters();
    priya.send(&you);
    world.pass(29 * DAY);
    assert_eq!((you.list.requests().len(), rahul.list.letters().len(), rahul.list.waiting().len()), (1, 1, 1));
    world.pass(2 * DAY);
    assert_eq!((you.list.requests().len(), rahul.list.letters().len(), rahul.list.waiting().len()), (0, 0, 0));
    assert!(!you.list.receive(&late[0].bytes()).unwrap());
    assert_eq!(you.list.accept(&priya.id()), Err(Problem::NoRequest));
}

#[test]
fn a_new_name_reaches_everybody_and_an_older_card_doesnt_count() {
    let world = World::new();
    let (you, rahul, sam) = (world.person("You"), world.person("Rahul"), world.person("Sam"));
    connect(&rahul, &you);
    sam.list.ask(&you.link()).unwrap();
    sam.send(&you);
    let mut cards = vec![];
    for name in ["Rahul K", "Rahul Kumar"] {
        rahul.list.set_name(name).unwrap();
        cards.extend(rahul.list.letters());
        rahul.send(&you);
    }
    assert_eq!(you.list.connections()[0].card.name, "Rahul Kumar");
    assert!(cards.len() == 2 && !you.list.receive(&cards[0].bytes()).unwrap());
    assert_eq!(you.list.connections()[0].card.name, "Rahul Kumar");
    sam.list.set_name("Samira").unwrap(); // while the answer is on its way
    you.list.accept(&sam.id()).unwrap();
    you.send(&sam);
    sam.send(&you);
    assert_eq!(you.list.connections()[1].card.name, "Samira");
}

#[test]
fn a_card_with_somebody_elses_mac_is_refused() {
    let world = World::new();
    let (rahul, priya) = (world.person("Rahul"), world.person("Priya"));
    let (key, lends, uses) = (rahul.key("person"), rahul.key("host-identity"), rahul.key("link-identity"));
    let own = CardMac::new(&rahul.id(), &lends, &uses);
    let theirs = CardMac::new(&priya.id(), &priya.key("host-identity"), &priya.key("link-identity"));
    let card = |macs| Card { person: rahul.id(), name: "Rahul".into(), number: 1, macs };
    let good = card(vec![own.clone()]).signed(&key);
    assert!(Card::check(&good).unwrap().macs[0] == own);
    let swapped: CardMac = serde_json::from_value({
        let mut mac = serde_json::to_value(&own).unwrap();
        mac["uses"] = priya.key("link-identity").id().to_string().into();
        mac
    })
    .unwrap();
    for macs in [vec![theirs], vec![swapped], vec![own.clone(), own.clone()], vec![]] {
        assert_eq!(Card::check(&card(macs).signed(&key)), None);
    }
    assert_eq!(Card::check(&card(vec![own.clone()]).signed(&priya.key("person"))), None); // forged
    let edited = Signed { text: good.text.replace("Rahul", "Srujan"), ..good };
    assert_eq!(Card::check(&edited), None);
    let odd = Card { name: "Rahul\u{202e}".into(), ..card(vec![own]) };
    assert_eq!(Card::check(&odd.signed(&key)), None);
}

#[test]
fn names() {
    assert_eq!(tidy_name(" Zoë  \n 李 ").as_deref(), Some("Zoë 李"));
    for bad in ["", "  ", "a\u{202e}b", "a\u{0}b", &"x".repeat(41)] {
        assert_eq!(tidy_name(bad), None, "{bad:?}");
    }
}

#[test]
fn the_largest_message_fits_in_a_mailbox() {
    let new = || Key::of(&keyfile::generate()).unwrap();
    let person = new();
    let macs = (0..MOST_MACS).map(|_| CardMac::new(&person.id(), &new(), &new())).collect();
    let card = Card { person: person.id(), name: "\u{1f980}".repeat(40), number: 1 << 40, macs };
    let signed = card.signed(&person);
    assert!(Card::check(&signed).is_some());
    let text = serde_json::to_string(&signed).unwrap();
    // The message around it: IDs, stamps and a signature, about 600 bytes, and 48 for sealing.
    assert!(serde_json::to_string(&text).unwrap().len() + 700 < 4096, "{}", text.len());
}

#[test]
fn fifty_connections_and_no_more() {
    let world = World::new();
    let you = world.person("You");
    let others: Vec<_> = (0..MOST_CONNECTIONS).map(|n| world.person(&format!("Person {n}"))).collect();
    others.iter().for_each(|other| connect(other, &you));
    let (late, macs) = (world.person("Late"), you.list.people());
    assert_eq!(macs.values().collect::<BTreeSet<_>>().len(), MOST_CONNECTIONS);
    assert_eq!(you.list.ask(&late.link()), Err(Problem::Full));
    late.list.ask(&you.link()).unwrap();
    late.send(&you);
    assert_eq!(you.list.accept(&late.id()), Err(Problem::Full));
    you.list.disconnect(&others[0].id()).unwrap();
    you.list.accept(&late.id()).unwrap(); // the request is still there
    you.send(&late);
    assert!(late.knows(&you));
}

#[test]
fn the_list_is_kept_and_private_and_holds_no_key() {
    let (world, dir) = (World::new(), TempDir::new());
    let rahul = world.person("Rahul");
    let (path, keys) = (dir.join("connections.json"), Arc::new(MemorySecrets::default()));
    let open = |keys: &Arc<MemorySecrets>| {
        let list = Connections::open(Some(path.clone()), keys.clone(), world.clock(), unwatched());
        Person { list, keys: keys.clone() }
    };
    let you = open(&keys);
    you.list.set_name("You").unwrap();
    connect(&rahul, &you);
    you.list.ask(&world.person("Priya").link()).unwrap();
    let again = open(&keys);
    assert!(again.knows(&rahul) && again.link() == you.link() && again.id() == you.id());
    assert_eq!((again.list.waiting(), again.list.letters()), (you.list.waiting(), you.list.letters()));
    let text = std::fs::read_to_string(&path).unwrap();
    for account in ["person", "host-identity", "link-identity"] {
        assert!(!text.contains(&keys.get(account).unwrap().unwrap()));
    }
    #[cfg(unix)]
    {
        use std::os::unix::fs::PermissionsExt;
        assert_eq!(std::fs::metadata(&path).unwrap().permissions().mode() & 0o777, 0o600);
    }
    // On another Mac's Keychain it's somebody else's list.
    let stranger = open(&Arc::new(MemorySecrets::default()));
    assert_eq!((stranger.list.link(), stranger.list.name().as_deref()), (Err(Problem::NoName), Some("You")));
    stranger.list.set_name("You").unwrap();
    assert!(stranger.list.connections().is_empty() && stranger.link() != you.link());
    std::fs::write(&path, "{").unwrap();
    assert!(open(&keys).list.connections().is_empty() && dir.join("connections.json.broken").exists());
}
