//! One person with several Macs: added by a link that works once, told by the main Mac who they're
//! connected with (SPEC-connections: Your other Macs).

mod common;
mod people;

use std::sync::Arc;

use common::*;
use people::*;
use postlab_core::card::MOST_MACS;
use postlab_core::connections::{Asked, Connections, Problem};
use postlab_core::identity::Id;
use postlab_core::secrets::MemorySecrets;

const MINUTE: i64 = 60;
const DAY: i64 = 24 * 3600;

/// A Mac on which PostLab was just opened.
fn fresh(world: &World) -> Person {
    let keys = Arc::new(MemorySecrets::default());
    Person { list: Arc::new(Connections::open(None, keys.clone(), world.clock(), unwatched())), keys }
}

fn mac_link(main: &Person) -> String {
    main.list.add_mac().unwrap();
    format!("https://example.test/connect#{}", main.list.mac_link().unwrap().0)
}

/// `other` becomes one of `main`'s.
fn add(main: &Person, other: &Person) {
    other.list.join(&mac_link(main)).unwrap();
    other.send(main);
    main.list.confirm_mac(&main.list.new_mac().unwrap().person).unwrap();
    main.send(other);
    other.send(main);
    main.send(other);
    assert!(!other.list.is_main() && other.list.joining().is_none());
}

fn connect(one: &Person, two: &Person) {
    assert_eq!(one.list.ask(&two.link()), Ok(Asked::Waiting));
    one.send(two);
    two.list.accept(&one.id()).unwrap();
    two.send(one);
}

/// Whose Mac `other` is to `one`, if it's let in there and can be used from there.
fn whose(one: &Person, other: &Person) -> Option<Id> {
    let (uses, lends) = (other.key("link-identity").id(), other.key("host-identity").id());
    let owner = one.list.people().get(&uses).copied();
    assert_eq!(owner.is_some(), one.list.macs().iter().any(|mac| mac.id == lends));
    assert_eq!(owner.is_some(), one.list.known().contains(&uses));
    owner
}

fn names(person: &Person) -> Vec<String> {
    let mut names: Vec<_> = person.list.everyone().into_iter().map(|p| p.name).collect();
    names.sort();
    names
}

#[test]
fn a_mac_is_added_and_everybody_connected_has_it() {
    let world = World::new();
    let (you, rahul, mini) = (world.person("Srujan"), world.person("Rahul"), fresh(&world));
    connect(&you, &rahul);
    let link = mac_link(&you);
    let opened = mini.list.read_link(&link).unwrap();
    assert!(opened.adds_mac && opened.name == "Srujan" && opened.person == you.id());
    mini.list.join(&link).unwrap();
    mini.send(&you);
    let asks = you.list.new_mac().unwrap();
    assert_eq!(asks.number, mini.list.joining().unwrap().number);
    // Nothing without a yes on the main Mac.
    assert!(whose(&you, &mini).is_none() && whose(&mini, &you).is_none() && mini.list.is_main());
    you.list.confirm_mac(&asks.person).unwrap();
    assert!(you.list.new_mac().is_none() && you.list.mac_link().is_none());
    you.send(&rahul);
    you.send(&mini);
    assert_eq!(whose(&rahul, &mini), Some(you.id())); // without being asked again
    assert_eq!(whose(&rahul, &you), Some(you.id()));
    assert_eq!(whose(&mini, &rahul), Some(rahul.id()));
    assert_eq!((whose(&mini, &you), whose(&you, &mini)), (Some(you.id()), Some(you.id())));
    assert_eq!(whose(&mini, &mini), None);
    assert_eq!((mini.list.name().as_deref(), names(&mini)), (Some("Srujan"), vec!["Rahul".to_string()]));
    assert!(you.list.is_main() && !mini.list.is_main());
    assert_eq!((you.list.my_macs().len(), mini.list.my_macs().len()), (1, 1));
}

#[test]
fn its_link_works_once_for_ten_minutes_and_only_for_that() {
    let world = World::new();
    let (you, rahul) = (world.person("You"), world.person("Rahul"));
    let link = mac_link(&you);
    assert_eq!(rahul.list.ask(&link), Err(Problem::NotALink));
    assert_eq!(rahul.list.join(&you.link()), Err(Problem::NotALink));
    assert_eq!(you.list.read_link(&link), Err(Problem::OwnMacLink));
    let (one, two, late) = (fresh(&world), fresh(&world), fresh(&world));
    one.list.join(&link).unwrap();
    two.list.join(&link).unwrap();
    one.send(&you);
    two.send(&you);
    assert_eq!(you.list.new_mac().unwrap().person, one.id());
    assert!(two.list.joining().unwrap().ended); // and hears so
    you.list.stop_adding().unwrap();
    assert_eq!(you.list.confirm_mac(&one.id()), Err(Problem::NoRequest));
    let link = mac_link(&you);
    world.pass(10 * MINUTE);
    assert!(you.list.mac_link().is_none());
    late.list.join(&link).unwrap();
    late.send(&you);
    assert!(you.list.new_mac().is_none() && late.list.joining().unwrap().ended);
    late.list.stop_joining().unwrap();
    assert!(late.list.joining().is_none() && late.list.is_main());
}

#[test]
fn a_removed_mac_uses_and_lends_nothing() {
    let world = World::new();
    let (you, rahul, mini) = (world.person("You"), world.person("Rahul"), fresh(&world));
    connect(&you, &rahul);
    add(&you, &mini);
    you.send(&rahul);
    let old = you.list.letters();
    assert!(old.is_empty());
    you.list.remove_mac(&mini.id()).unwrap();
    assert!(whose(&you, &mini).is_none());
    you.send(&rahul);
    assert!(whose(&rahul, &mini).is_none() && whose(&rahul, &you).is_some());
    you.send(&mini);
    assert!(mini.list.is_main() && mini.list.people().is_empty() && mini.list.macs().is_empty());
    assert!(mini.list.link().is_ok()); // it's on its own again
    add(&you, &mini);
    you.send(&rahul);
    assert_eq!(whose(&rahul, &mini), Some(you.id()));
}

#[test]
fn it_can_leave_by_itself() {
    let world = World::new();
    let (you, rahul, mini) = (world.person("You"), world.person("Rahul"), fresh(&world));
    connect(&you, &rahul);
    add(&you, &mini);
    mini.list.leave().unwrap();
    assert!(mini.list.is_main() && mini.list.people().is_empty());
    mini.send(&you);
    assert!(whose(&you, &mini).is_none() && you.list.my_macs().is_empty());
    you.send(&rahul);
    assert!(whose(&rahul, &mini).is_none());
}

#[test]
fn whatever_changes_on_the_main_mac_reaches_the_others() {
    let world = World::new();
    let (you, rahul, priya) = (world.person("You"), world.person("Rahul"), world.person("Priya"));
    let (mini, studio) = (fresh(&world), fresh(&world));
    connect(&you, &rahul);
    add(&you, &mini);
    add(&you, &studio);
    you.send(&mini);
    assert_eq!(whose(&mini, &studio), Some(you.id()));
    connect(&you, &priya);
    rahul.list.set_lending(false).unwrap();
    rahul.send(&you);
    you.list.set_name("Srujan").unwrap();
    for mac in [&mini, &studio] {
        you.send(mac);
        assert_eq!(names(mac), ["Priya", "Rahul"]);
        assert_eq!(mac.list.name().as_deref(), Some("Srujan"));
        assert!(!mac.list.macs().iter().find(|m| m.owner == "Rahul").unwrap().lending);
        assert_eq!(mac.list.people(), {
            let mut people = you.list.people();
            people.remove(&mac.key("link-identity").id());
            people.insert(you.key("link-identity").id(), you.id());
            people
        });
    }
    you.list.disconnect(&rahul.id()).unwrap();
    you.send(&mini);
    assert!(whose(&mini, &rahul).is_none() && whose(&studio, &rahul).is_some());
    assert_eq!(names(&mini), ["Priya"]);
}

#[test]
fn turning_sharing_off_there_reaches_everybody() {
    let world = World::new();
    let (you, rahul, mini) = (world.person("You"), world.person("Rahul"), fresh(&world));
    connect(&you, &rahul);
    add(&you, &mini);
    let lends = |on: &Person| {
        let id = mini.key("host-identity").id();
        on.list.macs().iter().find(|mac| mac.id == id).unwrap().lending
    };
    mini.list.set_lending(false).unwrap();
    mini.list.set_lending(true).unwrap();
    mini.list.set_lending(false).unwrap();
    assert_eq!(mini.list.letters().len(), 1); // only the latest matters
    mini.send(&you);
    you.send(&rahul);
    assert!(!lends(&you) && !lends(&rahul));
}

#[test]
fn a_mac_that_wasnt_shared_when_it_joined_isnt_lent() {
    let world = World::new();
    let (you, mini) = (world.person("You"), fresh(&world));
    mini.list.set_lending(false).unwrap();
    add(&you, &mini);
    assert!(!you.list.macs()[0].lending);
}

#[test]
fn what_a_mac_had_of_its_own_ends_once_its_added() {
    let world = World::new();
    let (you, rahul, mini) = (world.person("You"), world.person("Rahul"), world.person("Mini"));
    connect(&mini, &rahul);
    connect(&mini, &you); // as people do before they know about this
    let old_link = mini.link();
    mini.list.join(&mac_link(&you)).unwrap();
    assert!(mini.knows(&rahul)); // not yet
    mini.send(&you);
    you.list.confirm_mac(&mini.id()).unwrap();
    assert!(you.list.everyone().is_empty() && you.list.my_macs().len() == 1);
    you.send(&mini);
    mini.send(&rahul);
    assert!(rahul.list.everyone().is_empty() && mini.list.everyone().is_empty());
    let sam = world.person("Sam");
    sam.list.ask(&old_link).unwrap();
    sam.send(&mini);
    assert!(sam.list.waiting()[0].ended && mini.list.requests().is_empty());
    assert_eq!(whose(&you, &mini), Some(you.id()));
}

#[test]
fn leaving_or_cancelling_loses_no_message_to_anybody_else() {
    let world = World::new();
    let (you, rahul, mini) = (world.person("You"), world.person("Rahul"), world.person("Mini"));
    connect(&mini, &rahul);
    connect(&mini, &you);
    mini.list.set_name("Studio").unwrap();
    mini.list.join(&mac_link(&you)).unwrap();
    mini.list.stop_joining().unwrap();
    mini.send(&you);
    assert_eq!(names(&you), ["Studio"]);
    add(&you, &mini);
    mini.list.leave().unwrap(); // before Rahul heard that he isn't connected with it any more
    mini.send(&rahul);
    assert!(rahul.list.everyone().is_empty());
}

#[test]
fn only_the_main_mac_connects() {
    let world = World::new();
    let (you, rahul, mini) = (world.person("You"), world.person("Rahul"), fresh(&world));
    add(&you, &mini);
    let no = Err(Problem::NotMain);
    assert_eq!(mini.list.ask(&rahul.link()), Err(Problem::NotMain));
    assert_eq!(mini.list.read_link(&rahul.link()), Err(Problem::NotMain));
    assert_eq!(mini.list.link(), Err(Problem::NotMain));
    assert_eq!((mini.list.set_name("Else"), mini.list.new_link(), mini.list.add_mac()), (no.clone(), no.clone(), no));
}

#[test]
fn a_mac_thats_off_for_long_gets_the_latest_in_few_messages() {
    let world = World::new();
    let (you, rahul, priya, mini) = (world.person("You"), world.person("Rahul"), world.person("Priya"), fresh(&world));
    connect(&you, &rahul);
    connect(&you, &priya);
    add(&you, &mini);
    let to_mini = || you.list.letters().into_iter().filter(|l| l.to == mini.id()).count();
    for day in 0..20 {
        world.pass(DAY);
        rahul.list.set_lending(day % 2 == 0).unwrap();
        rahul.send(&you);
        assert!(to_mini() <= 1);
    }
    you.list.disconnect(&priya.id()).unwrap();
    world.pass(31 * DAY); // what was on its way is gone
    you.list.set_lending(false).unwrap();
    assert_eq!(names(&mini).len(), 2);
    you.list.set_lending(true).unwrap();
    you.send(&mini);
    assert_eq!(names(&mini), ["Rahul"]);
}

#[test]
fn late_and_repeated_messages_change_nothing() {
    let world = World::new();
    let (you, rahul, mini) = (world.person("You"), world.person("Rahul"), fresh(&world));
    connect(&you, &rahul);
    add(&you, &mini);
    you.list.set_name("Two").unwrap();
    let older = you.list.letters().into_iter().find(|l| l.to == mini.id()).unwrap();
    you.list.set_name("Three").unwrap();
    you.list.disconnect(&rahul.id()).unwrap();
    you.send(&mini);
    mini.list.receive(&older.bytes()).unwrap();
    assert_eq!((mini.list.name().as_deref(), names(&mini).len()), (Some("Three"), 0));
    you.list.remove_mac(&mini.id()).unwrap();
    you.send(&mini);
    assert!(!mini.list.receive(&older.bytes()).unwrap() && mini.list.is_main());
}

#[test]
fn nobody_else_can_tell_a_mac_anything() {
    let world = World::new();
    let (you, rahul, eve) = (world.person("You"), world.person("Rahul"), world.person("Eve"));
    let (mini, eves) = (fresh(&world), fresh(&world));
    connect(&you, &rahul);
    connect(&eve, &rahul);
    add(&you, &mini);
    add(&eve, &eves);
    eve.list.set_name("Mallory").unwrap();
    for letter in eve.list.letters() {
        assert!(!mini.list.receive(&letter.bytes()).unwrap()); // sealed for another Mac
    }
    assert_eq!(names(&mini), ["Rahul"]);
    // A Mac that signed for Eve can't be put on your card.
    let new = fresh(&world);
    new.list.join(&mac_link(&eve)).unwrap();
    you.list.add_mac().unwrap();
    new.list.letters().iter().for_each(|letter| assert!(!you.list.receive(&letter.bytes()).unwrap()));
    assert!(you.list.new_mac().is_none());
}

#[test]
fn six_macs_and_no_more_and_fifty_people_fit() {
    let world = World::new();
    let you = world.person("You");
    let macs: Vec<_> = (1..MOST_MACS).map(|_| fresh(&world)).collect();
    macs.iter().for_each(|mac| add(&you, mac));
    assert_eq!(you.list.add_mac(), Err(Problem::MacsFull));
    you.list.remove_mac(&macs[0].id()).unwrap();
    // Everybody has a long name and two Macs.
    let people: Vec<_> = (0..50).map(|n| world.person(&format!("{n:0>3}{}", "é".repeat(37)))).collect();
    for person in &people {
        connect(person, &you);
        add(person, &fresh(&world));
        person.send(&you);
    }
    let late = fresh(&world);
    late.list.join(&mac_link(&you)).unwrap();
    late.send(&you);
    you.list.confirm_mac(&late.id()).unwrap();
    let letters: Vec<_> = you.list.letters().into_iter().filter(|l| l.to == late.id()).collect();
    assert!(letters.iter().all(|letter| letter.bytes().len() <= 4096));
    println!("{} messages for 50 people with 2 Macs each", letters.len());
    // In any order.
    letters.iter().rev().for_each(|letter| assert!(late.list.receive(&letter.bytes()).unwrap()));
    assert_eq!((late.list.everyone().len(), late.list.macs().len()), (50, 100 + MOST_MACS - 1));
}
