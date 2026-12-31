//! Inviting, pressing the link and ending it, between Connections that only get each other's sealed
//! letters.

mod common;
mod people;

use std::sync::Arc;

use common::*;
use people::{connect, *};
use postlab_core::card::{Card, CardMac, fitting_name, tidy_name};
use postlab_core::connections::{Connections, Problem, Taken};
use postlab_core::identity::{Key, Signed};
use postlab_core::keyfile;
use postlab_core::secrets::{MemorySecrets, Secrets};

const DAY: i64 = 24 * 3600;

#[test]
fn pressing_a_link_connects_both() {
    let world = World::new();
    let (you, rahul) = (world.person("Srujan"), world.person("  Rahul's   Air "));
    let link = you.link();
    assert_eq!(you.list.invitations().len(), 1);
    let opened = rahul.list.read_link(&link).unwrap();
    assert_eq!((opened.person, opened.name.as_str()), (you.id(), "Srujan"));
    assert!(rahul.list.waiting().is_empty() && rahul.list.letters().is_empty()); // only reading does nothing
    rahul.list.connect(&link).unwrap();
    assert_eq!(rahul.list.waiting()[0].name, "Srujan");
    assert!(!rahul.knows(&you)); // your Mac decides
    rahul.send(&you);
    assert!(you.knows(&rahul) && you.list.invitations().is_empty());
    assert_eq!(you.list.connections()[0].card.name, "Rahul's Air");
    you.send(&rahul);
    assert!(rahul.knows(&you) && rahul.list.waiting().is_empty());
    assert_eq!(rahul.list.connections()[0].card.name, "Srujan");
    assert!(rahul.list.letters().is_empty() && you.list.letters().is_empty());
}

#[test]
fn a_link_is_for_one_person_also_when_two_press_at_once() {
    let world = World::new();
    let (you, rahul, eve) = (world.person("You"), world.person("Rahul"), world.person("Eve"));
    let link = you.link();
    rahul.list.connect(&link).unwrap();
    eve.list.connect(&link).unwrap();
    rahul.send(&you);
    eve.send(&you);
    you.send(&rahul);
    you.send(&eve);
    assert!(you.knows(&rahul) && rahul.knows(&you) && !you.knows(&eve) && !eve.knows(&you));
    assert_eq!((eve.failed(&you), eve.list.letters().len()), (Some(Taken::Used), 0));
    eve.list.connect(&you.link()).unwrap(); // but a new one works, and takes the old one's place
    assert_eq!((eve.list.waiting().len(), eve.failed(&you)), (1, None));
    eve.send(&you);
    you.send(&eve);
    assert!(eve.knows(&you) && eve.list.waiting().is_empty());
}

#[test]
fn a_link_works_for_seven_days_or_until_its_cancelled() {
    let world = World::new();
    let (you, rahul, priya) = (world.person("You"), world.person("Rahul"), world.person("Priya"));
    let (old, cancelled) = (you.link(), you.link());
    rahul.list.connect(&old).unwrap();
    priya.list.connect(&cancelled).unwrap();
    let newest = &you.list.invitations()[0];
    assert!(cancelled.ends_with(&newest.link) && newest.until == Some(newest.made + 7 * DAY));
    you.list.cancel_invitation(&newest.secret).unwrap();
    assert_eq!(you.list.invitations().len(), 1);
    priya.send(&you);
    assert_eq!(priya.failed(&you), Some(Taken::Ended));
    world.pass(7 * DAY);
    assert!(you.list.invitations().is_empty());
    rahul.send(&you);
    assert_eq!(rahul.failed(&you), Some(Taken::Ended));
    assert!(you.list.connections().is_empty() && you.list.letters().is_empty());
    rahul.list.stop_waiting(&you.id()).unwrap();
    assert!(rahul.list.waiting().is_empty());
}

#[test]
fn one_moment_before_it_ends_it_still_works() {
    let world = World::new();
    let (you, rahul) = (world.person("You"), world.person("Rahul"));
    rahul.list.connect(&you.link()).unwrap();
    world.pass(7 * DAY - 1);
    rahul.send(&you);
    world.pass(300 * DAY); // your Mac, or theirs, was off for long
    you.send(&rahul);
    assert!(rahul.knows(&you) && you.knows(&rahul));
}

#[test]
fn two_who_invited_each_other_are_connected_once_in_any_order() {
    for order in 0..4 {
        let world = World::new();
        let (a, b) = (world.person("A"), world.person("B"));
        a.list.connect(&b.link()).unwrap();
        b.list.connect(&a.link()).unwrap();
        let (to_b, to_a) = (a.list.letters(), b.list.letters());
        if order == 0 {
            // They cross.
            assert_eq!(b.list.receive(to_b[0].sealed()), Taken::Saved);
            assert_eq!(a.list.receive(to_a[0].sealed()), Taken::Saved);
            a.list.letter_done(&to_b[0], Taken::Saved);
            b.list.letter_done(&to_a[0], Taken::Saved);
        } else {
            b.send(&a);
            assert!(a.knows(&b));
            if order == 2 {
                b.list.receive(to_b[0].sealed()); // was on its way already
            }
        }
        if order != 3 {
            a.send(&b);
        }
        b.send(&a);
        a.send(&b);
        assert!(a.knows(&b) && b.knows(&a), "order {order}");
        assert!(a.list.waiting().is_empty() && b.list.waiting().is_empty(), "order {order}");
        assert!(a.list.letters().is_empty() && b.list.letters().is_empty(), "order {order}");
        a.list.disconnect(&b.id()).unwrap(); // and each has the other's stamp
        a.send(&b);
        assert!(!b.knows(&a), "order {order}");
    }
}

#[test]
fn whoever_lost_the_answer_gets_the_same_one() {
    let world = World::new();
    let (you, rahul) = (world.person("You"), world.person("Rahul"));
    let link = you.link();
    rahul.list.connect(&link).unwrap();
    let asked = rahul.list.letters();
    rahul.list.connect(&link).unwrap(); // pressed twice
    assert_eq!(rahul.list.letters(), asked);
    for _ in 0..3 {
        assert_eq!(you.list.receive(asked[0].sealed()), Taken::Saved); // it came, and nobody heard so
    }
    assert!(you.list.connections().len() == 1 && you.list.letters().len() == 1);
    // Rahul gives up, and presses again.
    rahul.list.stop_waiting(&you.id()).unwrap();
    assert!(rahul.list.letters().is_empty());
    rahul.list.connect(&link).unwrap();
    rahul.send(&you);
    assert!(you.list.connections().len() == 1 && you.list.letters().len() == 1);
    you.send(&rahul);
    assert!(rahul.knows(&you) && you.knows(&rahul));
}

#[test]
fn taking_it_back_after_the_other_said_yes_ends_it_there_too() {
    let world = World::new();
    let (you, rahul) = (world.person("You"), world.person("Rahul"));
    rahul.list.connect(&you.link()).unwrap();
    rahul.send(&you);
    rahul.list.stop_waiting(&you.id()).unwrap();
    assert!(you.knows(&rahul));
    you.send(&rahul); // and Rahul's Mac says that there's no such thing
    assert!(!you.knows(&rahul) && !rahul.knows(&you) && you.list.letters().is_empty());
}

#[test]
fn disconnecting_ends_it_on_both_sides_and_nothing_old_brings_it_back() {
    let world = World::new();
    let (you, rahul) = (world.person("You"), world.person("Rahul"));
    let link = you.link();
    rahul.list.connect(&link).unwrap();
    let mut old = rahul.send(&you);
    let welcome = you.send(&rahul);
    you.list.disconnect(&rahul.id()).unwrap();
    assert!(!you.knows(&rahul)); // at once, whatever happens to the message
    old.clear();
    let goodbye = you.send(&rahul);
    assert!(goodbye.len() == 1 && !rahul.knows(&you));
    assert_ne!(rahul.list.receive(welcome[0].sealed()), Taken::Saved);
    rahul.list.connect(&link).unwrap(); // the link doesn't let Rahul back in
    rahul.send(&you);
    assert_eq!(rahul.failed(&you), Some(Taken::Ended));
    assert!(!rahul.knows(&you) && !you.knows(&rahul));
    connect(&you, &rahul); // again, the other way round
    assert_ne!(rahul.list.receive(goodbye[0].sealed()), Taken::Saved);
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
fn connected_and_ended_before_they_heard_of_either() {
    let world = World::new();
    let (you, rahul) = (world.person("You"), world.person("Rahul"));
    rahul.list.connect(&you.link()).unwrap();
    rahul.send(&you);
    let welcome = you.list.letters();
    you.list.disconnect(&rahul.id()).unwrap();
    you.send(&rahul);
    assert_eq!(rahul.failed(&you), Some(Taken::Ended));
    assert_eq!(rahul.list.receive(welcome[0].sealed()), Taken::Ended); // overtaken
    assert!(!rahul.knows(&you));
}

#[test]
fn someone_who_lost_their_list_needs_a_new_link() {
    let world = World::new();
    let (you, rahul) = (world.person("You"), world.person("Rahul"));
    connect(&rahul, &you);
    let again = |link: &str| {
        let list = Arc::new(Connections::open(None, rahul.keys.clone(), world.clock(), unwatched(), None));
        list.set_name("Rahul").unwrap();
        list.connect(link).unwrap();
        Person { list, keys: rahul.keys.clone() }
    };
    let fresh = again(&you.link());
    fresh.send(&you);
    you.send(&fresh);
    assert!(fresh.knows(&you) && you.knows(&fresh) && you.list.connections().len() == 1);
    // Without one, whoever still has them hears it at the next message.
    let lost = Person {
        list: Arc::new(Connections::open(None, rahul.keys.clone(), world.clock(), unwatched(), None)),
        keys: rahul.keys.clone(),
    };
    you.list.set_name("Yours").unwrap();
    let card = you.list.letters().remove(0);
    you.list.letter_done(&card, lost.list.receive(card.sealed()));
    assert!(!you.knows(&lost));
}

#[test]
fn links_that_dont_work() {
    let world = World::new();
    let you = world.person("You");
    let link = you.link();
    let bare = link.split_once('#').unwrap().1;
    let sam = world.person("Sam");
    assert!(sam.list.read_link(bare).is_ok() && sam.list.read_link(&format!("  {link}\n")).is_ok());
    for read in [you.list.read_link(&link).map(drop), you.list.connect(&link)] {
        assert_eq!(read, Err(Problem::OwnLink));
    }
    let damaged = [link[..link.len() - 30].to_string(), format!("{link}.x"), String::new(), "hello".into()];
    let zeros = format!("1.{0}.{0}.{1}.WW91", "A".repeat(43), "a".repeat(43)); // no such ID
    for text in damaged.iter().chain([&zeros, &link.replace("#1.", "#2."), &link.replace("#1.", "#mac1.")]) {
        assert_eq!(sam.list.read_link(text), Err(Problem::NotALink), "{text}");
        assert_eq!(sam.list.connect(text), Err(Problem::NotALink), "{text}");
    }
    connect(&sam, &you);
    for read in [sam.list.read_link(&link).map(drop), sam.list.connect(&link)] {
        assert_eq!(read, Err(Problem::Connected("You".into())));
    }
    assert_eq!(you.list.invitations().len(), 1); // so it's still for somebody
}

#[test]
fn a_mac_is_called_what_macos_calls_it() {
    let world = World::new();
    let open = |called| Connections::open(None, Arc::<MemorySecrets>::default(), world.clock(), unwatched(), called);
    assert_eq!(
        (open(Some(" Asha\u{2019}s  Air\n")).name(), open(None).name()),
        ("Asha\u{2019}s Air".into(), "Mac".into())
    );
    let (you, sam) = (open(Some("Asha's Air")), world.person("Sam"));
    let link = whole(&you.invite().unwrap());
    assert_eq!(sam.list.read_link(&link).unwrap().name, "Asha's Air");
}

#[test]
fn only_a_new_name_is_told() {
    let world = World::new();
    let (you, rahul) = (world.person("Air"), world.person("Rahul"));
    connect(&rahul, &you);
    for same in ["Air", " Air\n", "A\u{200b}ir"] {
        you.list.set_name(same).unwrap();
        assert!(you.list.letters().is_empty());
    }
    you.list.set_name("Studio").unwrap();
    assert_eq!(you.send(&rahul).len(), 1);
    assert_eq!((rahul.list.macs()[0].name.as_str(), you.list.name()), ("Studio", "Studio".into()));
}

#[test]
fn nobody_gets_in_without_a_link() {
    let world = World::new();
    let (you, rahul, mallory) = (world.person("You"), world.person("Rahul"), world.person("Mallory"));
    let link = you.link();
    rahul.list.connect(&link).unwrap();
    let asked = rahul.list.letters().remove(0);
    let mut changed = asked.sealed().to_string();
    changed.replace_range(80..81, if &changed[80..81] == "A" { "B" } else { "A" });
    for nonsense in [&changed, "hello", "", "%%%"] {
        assert_eq!(you.list.receive(nonsense), Taken::Ended);
    }
    assert_eq!(mallory.list.receive(asked.sealed()), Taken::Ended); // sealed for somebody else
    // With a secret she made up, though she has everything else.
    let secret = you.list.invitations()[0].secret.clone();
    mallory.list.connect(&link.replace(&secret, &keyfile::generate())).unwrap();
    mallory.send(&you);
    assert_eq!(mallory.failed(&you), Some(Taken::Ended));
    // Whom Rahul is waiting for as well, she can't answer for you, nor use what he wrote.
    rahul.list.connect(&mallory.link()).unwrap();
    for letter in rahul.send(&mallory).iter().chain(&mallory.list.letters()) {
        assert_eq!(you.list.receive(letter.sealed()), Taken::Ended);
    }
    mallory.send(&rahul);
    assert!(rahul.knows(&mallory) && !rahul.knows(&you) && !you.knows(&rahul) && !you.knows(&mallory));
    assert_eq!(rahul.failed(&you), None);
    assert_eq!(you.list.invitations().len(), 1);
}

#[test]
fn a_new_name_reaches_everybody_and_an_older_card_doesnt_count() {
    let world = World::new();
    let (you, rahul, sam) = (world.person("You"), world.person("Rahul"), world.person("Sam"));
    connect(&rahul, &you);
    rahul.list.set_name("Rahul K").unwrap();
    let older = rahul.list.letters().remove(0);
    rahul.list.set_name("Rahul Kumar").unwrap();
    assert_eq!(rahul.send(&you).len(), 1); // only the last one matters
    you.list.receive(older.sealed());
    assert_eq!(you.list.connections()[0].card.name, "Rahul Kumar");
    sam.list.connect(&you.link()).unwrap();
    sam.send(&you);
    sam.list.set_name("Samira").unwrap(); // while the answer is on its way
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
    let card = |mac| Card { person: rahul.id(), name: "Rahul".into(), number: 1, mac };
    let good = card(own.clone()).signed(&key);
    assert!(Card::check(&good).unwrap().mac == own);
    let swapped: CardMac = serde_json::from_value({
        let mut mac = serde_json::to_value(&own).unwrap();
        mac["uses"] = priya.key("link-identity").id().to_string().into();
        mac
    })
    .unwrap();
    let one_for_both = CardMac::new(&rahul.id(), &lends, &lends);
    let the_persons_own = CardMac::new(&rahul.id(), &lends, &key);
    for mac in [theirs, swapped, one_for_both, the_persons_own] {
        assert_eq!(Card::check(&card(mac).signed(&key)), None);
    }
    assert_eq!(Card::check(&card(own.clone()).signed(&priya.key("person"))), None); // forged
    let edited = Signed { text: good.text.replace("Rahul", "Srujan"), ..good };
    assert_eq!(Card::check(&edited), None);
    let odd = Card { name: "Rahul\u{202e}".into(), ..card(own) };
    assert_eq!(Card::check(&odd.signed(&key)), None);
}

#[test]
fn names() {
    assert_eq!(tidy_name(" Zoë  \n 李 ").as_deref(), Some("Zoë 李"));
    for bad in ["", "  ", "a\u{202e}b", "a\u{0}b", &"x".repeat(41)] {
        assert_eq!(tidy_name(bad), None, "{bad:?}");
    }
    let long = format!("{} end", "x".repeat(39)); // cut where a space would be last
    for (called, name) in [
        (" Zoë  \n 李 ", "Zoë 李"),
        ("a\u{202e}b\u{0}c", "abc"),
        (&"x".repeat(41), &"x".repeat(40)),
        (&long, &"x".repeat(39)),
        ("", "Mac"),
        ("\u{200b} \n", "Mac"),
    ] {
        assert_eq!(fitting_name(called), name, "{called:?}");
        assert_eq!(tidy_name(&fitting_name(called)).as_deref(), Some(name));
    }
}

#[test]
fn the_largest_message_can_be_carried() {
    let new = || Key::of(&keyfile::generate()).unwrap();
    let person = new();
    let mac = CardMac::new(&person.id(), &new(), &new());
    let card = Card { person: person.id(), name: "\u{1f980}".repeat(40), number: 1 << 40, mac };
    let signed = card.signed(&person);
    assert!(Card::check(&signed).is_some());
    let text = serde_json::to_string(&signed).unwrap();
    // The message around it: IDs, stamps and a signature, about 600 bytes, and 48 for sealing.
    assert!(serde_json::to_string(&text).unwrap().len() + 700 < 4096, "{}", text.len());
}

/// What pressing `link` of `you`'s comes to.
fn press(link: &str, person: &Person, you: &Person) -> Option<Taken> {
    let _ = person.list.stop_waiting(&you.id());
    person.list.connect(link).unwrap();
    person.send(you);
    you.send(person);
    assert_eq!(person.knows(you), person.failed(you).is_none());
    assert_eq!(person.knows(you), you.knows(person));
    person.failed(you)
}

#[test]
fn one_link_connects_as_many_as_press_it_and_only_with_you() {
    let world = World::new();
    let you = world.person("You");
    let link = whole(&you.list.invite().unwrap());
    let made = you.list.invitations().remove(0);
    assert_eq!((made.until, made.places), (Some(made.made + 7 * DAY), None));
    let people: Vec<_> = (0..60).map(|n| world.person(&format!("Person {n}"))).collect();
    people.iter().for_each(|person| assert_eq!(press(&link, person, &you), None));
    assert_eq!(you.list.connections().len(), 60);
    assert_eq!(you.list.invitations()[0].joined, people.iter().map(Person::id).collect::<Vec<_>>());
    for person in &people {
        assert_eq!(person.list.people().into_keys().collect::<Vec<_>>(), [you.mac()]);
    }
}

#[test]
fn a_link_for_five_people_is_for_five() {
    let world = World::new();
    let you = world.person("You");
    let link = you.link_for(Some(7), Some(5));
    let people: Vec<_> = (0..5).map(|n| world.person(&format!("Person {n}"))).collect();
    people[..4].iter().for_each(|person| assert_eq!(press(&link, person, &you), None));
    // Somebody who lost their list presses it again, and somebody left and comes back.
    let list = Arc::new(Connections::open(None, people[0].keys.clone(), world.clock(), unwatched(), Some("Person 0")));
    assert_eq!(press(&link, &Person { list, keys: people[0].keys.clone() }, &you), None);
    people[1].list.disconnect(&you.id()).unwrap();
    people[1].send(&you);
    assert_eq!(you.list.connections().len(), 3);
    assert_eq!(press(&link, &people[1], &you), None);
    assert_eq!(you.list.invitations()[0].joined.len(), 4);
    assert_eq!(press(&link, &people[4], &you), None);
    assert!(you.list.invitations().is_empty()); // it's full
    assert_eq!(press(&link, &world.person("Late"), &you), Some(Taken::Used));
    // Whoever has a place keeps it.
    people[1].list.disconnect(&you.id()).unwrap();
    people[1].send(&you);
    assert_eq!(press(&link, &people[1], &you), None);
    assert_eq!(you.list.connections().len(), 5);
}

/// There's nothing to tell PostLab that two Macs are the same person's: each has its own place.
#[test]
fn somebody_with_two_macs_presses_the_link_on_both() {
    let world = World::new();
    let (you, laptop, mini) = (world.person("You"), world.person("Rahul"), world.person("Rahul"));
    let link = you.link_for(Some(7), Some(2));
    assert_eq!((press(&link, &laptop, &you), press(&link, &mini, &you)), (None, None));
    assert_eq!(you.list.macs().len(), 2);
    assert!(you.list.invitations().is_empty() && !laptop.knows(&mini));
    connect(&laptop, &mini); // with an ordinary link
    you.list.disconnect(&laptop.id()).unwrap();
    assert!(you.knows(&mini) && mini.knows(&laptop));
}

#[test]
fn a_link_works_for_as_long_as_it_says_and_some_for_ever() {
    for days in [1, 7, 30] {
        let world = World::new();
        let you = world.person("You");
        let link = you.link_for(Some(days), None);
        world.pass(i64::from(days) * DAY - 1);
        assert_eq!(press(&link, &world.person("Rahul"), &you), None, "{days}");
        world.pass(1);
        assert_eq!(press(&link, &world.person("Priya"), &you), Some(Taken::Ended), "{days}");
    }
    let world = World::new();
    let you = world.person("You");
    let link = you.link_for(None, None);
    world.pass(3650 * DAY);
    assert_eq!(press(&link, &world.person("Rahul"), &you), None);
    you.list.cancel_invitation(&you.list.invitations()[0].secret).unwrap();
    assert_eq!(press(&link, &world.person("Priya"), &you), Some(Taken::Ended));
    assert_eq!(you.list.connections().len(), 1); // Rahul stays
}

#[test]
fn copying_gives_the_same_link_for_as_long_as_it_works() {
    let world = World::new();
    let you = world.person("You");
    let invite = || you.list.invite().unwrap();
    let first = invite();
    assert_eq!(invite(), first);
    world.pass(7 * DAY);
    let second = invite();
    assert_ne!(second, first);
    you.list.cancel_invitation(&you.list.invitations()[0].secret).unwrap();
    assert_ne!(invite(), second);
    // One that was made since is the one to send, until it's full.
    let one = you.link();
    assert!(one.ends_with(&invite()) && you.list.invitations().len() == 2);
    assert_eq!(press(&one, &world.person("Rahul"), &you), None);
    assert!(!one.ends_with(&invite()) && you.list.invitations().len() == 1);
}

#[test]
fn whoever_you_disconnect_needs_a_link_that_was_made_later() {
    let world = World::new();
    let (you, rahul, priya) = (world.person("You"), world.person("Rahul"), world.person("Priya"));
    let (link, other) = (you.link_for(None, None), you.link_for(Some(1), Some(10)));
    assert_eq!(press(&link, &rahul, &you), None);
    you.list.disconnect(&rahul.id()).unwrap();
    you.send(&rahul);
    for link in [&link, &other] {
        assert_eq!(press(link, &rahul, &you), Some(Taken::Ended));
        let _ = priya.list.disconnect(&you.id());
        priya.send(&you);
        assert_eq!(press(link, &priya, &you), None); // for everybody else it works
    }
    assert_eq!(press(&you.link_for(None, None), &rahul, &you), None);
}

#[test]
fn a_new_name_is_in_the_links_too_and_the_old_ones_still_work() {
    let world = World::new();
    let (you, rahul) = (world.person("You"), world.person("Rahul"));
    let link = whole(&you.list.invite().unwrap());
    you.list.set_name("Srujan").unwrap();
    let newer = whole(&you.list.invite().unwrap());
    assert_eq!(rahul.list.read_link(&newer).unwrap().name, "Srujan");
    assert_eq!(you.list.invitations().len(), 1);
    assert_eq!(press(&link, &rahul, &you), None);
}

/// Until 0.7 a link was for one person. Those mustn't be for everybody now.
#[test]
fn a_list_from_before_keeps_its_people_and_not_its_links() {
    let (world, dir) = (World::new(), TempDir::new());
    let (path, keys) = (dir.join("connections.json"), Arc::new(MemorySecrets::default()));
    let open = || {
        let list = Arc::new(Connections::open(Some(path.clone()), keys.clone(), world.clock(), unwatched(), None));
        Person { list, keys: keys.clone() }
    };
    let (you, rahul) = (open(), world.person("Rahul"));
    connect(&rahul, &you);
    let link = you.link();
    let mut book: serde_json::Value = serde_json::from_slice(&std::fs::read(&path).unwrap()).unwrap();
    let made = book.as_object_mut().unwrap().remove("links").unwrap();
    let old = |i: &serde_json::Value| serde_json::json!({ "secret": i["secret"], "link": i["link"], "made": i["made"], "until": i["until"], "used_by": null });
    book["invitations"] = made.as_array().unwrap().iter().map(old).collect();
    std::fs::write(&path, book.to_string()).unwrap();
    let you = open();
    assert!(you.knows(&rahul) && you.list.invitations().is_empty());
    assert_eq!(press(&link, &world.person("Priya"), &you), Some(Taken::Ended));
}

#[test]
fn the_list_is_kept_and_private_and_holds_no_key() {
    let (world, dir) = (World::new(), TempDir::new());
    let rahul = world.person("Rahul");
    let (path, keys) = (dir.join("connections.json"), Arc::new(MemorySecrets::default()));
    let open = |keys: &Arc<MemorySecrets>| {
        let list = Arc::new(Connections::open(Some(path.clone()), keys.clone(), world.clock(), unwatched(), None));
        Person { list, keys: keys.clone() }
    };
    let you = open(&keys);
    you.list.set_name("You").unwrap();
    connect(&rahul, &you);
    let link = you.link();
    you.list.connect(&world.person("Priya").link()).unwrap();
    let again = open(&keys);
    assert!(again.knows(&rahul) && link.ends_with(&again.list.invitations()[0].link) && again.id() == you.id());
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
    stranger.list.set_name("Theirs").unwrap();
    assert!(stranger.list.connections().is_empty() && stranger.list.invitations().is_empty());
    std::fs::write(&path, "{").unwrap();
    assert!(open(&keys).list.connections().is_empty() && dir.join("connections.json.broken").exists());
}

/// "Saved" is a promise: whoever sent it deletes it then.
#[cfg(unix)]
#[test]
fn what_cant_be_saved_has_to_come_again() {
    use std::os::unix::fs::PermissionsExt;
    let (world, dir) = (World::new(), TempDir::new());
    let (folder, keys) = (dir.join("list"), Arc::new(MemorySecrets::default()));
    let may = |mode| std::fs::set_permissions(&folder, std::fs::Permissions::from_mode(mode)).unwrap();
    std::fs::create_dir(&folder).unwrap();
    let open = || Connections::open(Some(folder.join("c.json")), keys.clone(), world.clock(), unwatched(), None);
    let (you, rahul) = (Person { list: Arc::new(open()), keys: keys.clone() }, world.person("Rahul"));
    you.list.set_name("You").unwrap();
    connect(&rahul, &you);
    rahul.list.disconnect(&you.id()).unwrap();
    let goodbye = rahul.list.letters().remove(0);
    may(0o500);
    assert_eq!(you.list.receive(goodbye.sealed()), Taken::Later);
    assert_eq!(you.list.receive(goodbye.sealed()), Taken::Later);
    assert_eq!(open().connections().len(), 1);
    may(0o700);
    assert_ne!(you.list.receive(goodbye.sealed()), Taken::Later);
    assert!(open().connections().is_empty());
}
