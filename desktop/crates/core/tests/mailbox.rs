//! Connecting through a service, with either PostLab off at any step.

mod common;
mod people;

use std::collections::HashMap;
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::{Arc, Mutex};

use common::*;
use people::*;
use postlab_core::connections::{Asked, Letter, Mailbox};
use postlab_core::identity::Id;
use postlab_core::mailbox::{Direct, HttpOffice, Mail, MailError, PostOffice};
use sha2::{Digest, Sha256};

#[derive(Default)]
struct Boxed {
    link: String,
    stamps: Vec<String>,
    waiting: Vec<(u64, Vec<u8>)>,
}

/// `service/`, as far as PostLab can tell.
#[derive(Default)]
struct FakeOffice {
    boxes: Mutex<HashMap<Id, Boxed>>,
    /// Everything it ever saw.
    seen: Mutex<Vec<(Id, Vec<u8>)>>,
    down: AtomicBool,
}

impl FakeOffice {
    fn up(&self) -> Result<std::sync::MutexGuard<'_, HashMap<Id, Boxed>>, MailError> {
        if self.down.load(Ordering::Relaxed) { Err(MailError::Failed) } else { Ok(self.boxes.lock().unwrap()) }
    }

    fn waiting_for(&self, person: &Person) -> usize {
        self.boxes.lock().unwrap().get(&person.id()).map_or(0, |b| b.waiting.len())
    }
}

impl PostOffice for FakeOffice {
    fn open(&self, mailbox: &Mailbox) -> Result<(), MailError> {
        let mut boxes = self.up()?;
        let mine = boxes.entry(mailbox.id()).or_default();
        (mine.link, mine.stamps) = (mailbox.link.clone(), mailbox.stamps.clone());
        Ok(())
    }

    fn waiting(&self, mailbox: &Mailbox) -> Result<Vec<(u64, Vec<u8>)>, MailError> {
        self.up()?.get(&mailbox.id()).map(|b| b.waiting.clone()).ok_or(MailError::NoMailbox)
    }

    fn fetched(&self, mailbox: &Mailbox, through: u64) -> Result<(), MailError> {
        self.up()?.get_mut(&mailbox.id()).unwrap().waiting.retain(|(n, _)| *n > through);
        Ok(())
    }

    fn leave(&self, letter: &Letter) -> Result<(), MailError> {
        let mut boxes = self.up()?;
        let pass: String = Sha256::digest(&letter.pass).iter().map(|b| format!("{b:02x}")).collect();
        let theirs = boxes.get_mut(&letter.to).ok_or(MailError::Ended)?;
        if theirs.link != pass && !theirs.stamps.contains(&pass) {
            return Err(MailError::Ended);
        }
        let mut seen = self.seen.lock().unwrap();
        seen.push((letter.to, letter.bytes()));
        theirs.waiting.push((seen.len() as u64, letter.bytes()));
        Ok(())
    }
}

fn no_way() -> Direct {
    Arc::new(|_| false)
}

/// PostLab is on for as long as this lives.
fn on(person: &Person, office: &Arc<impl PostOffice + 'static>) -> Mail {
    Mail::new(person.list.clone(), office.clone(), no_way(), unwatched())
}

/// On for a moment, and off again before the other one is.
fn a_moment(person: &Person, office: &Arc<FakeOffice>) {
    let mail = on(person, office);
    wait_until("it's all delivered", || {
        mail.link_works() && person.list.letters().is_empty() && office.waiting_for(person) == 0
    });
}

#[test]
fn they_connect_without_ever_being_on_together() {
    let (world, office) = (World::new(), Arc::new(FakeOffice::default()));
    let (you, rahul) = (world.person("You"), world.person("Rahul"));
    a_moment(&you, &office);
    assert_eq!(rahul.list.ask(&you.link()), Ok(Asked::Waiting));
    a_moment(&rahul, &office);
    a_moment(&you, &office);
    assert_eq!(you.list.requests()[0].card.name, "Rahul");
    you.list.accept(&rahul.id()).unwrap();
    a_moment(&you, &office);
    assert!(you.knows(&rahul) && !rahul.knows(&you));
    a_moment(&rahul, &office);
    assert!(rahul.knows(&you));
    rahul.list.disconnect(&you.id()).unwrap();
    a_moment(&rahul, &office);
    a_moment(&you, &office);
    assert!(!you.knows(&rahul));
    // The service saw messages, and nothing in them.
    let seen = office.seen.lock().unwrap();
    assert_eq!(seen.len(), 3);
    for (_, bytes) in seen.iter() {
        let text = String::from_utf8_lossy(bytes);
        assert!(!text.contains("Rahul") && !text.contains(&rahul.id().to_string()));
    }
}

#[test]
fn two_who_ask_each_other_are_connected_when_both_are_on() {
    let (world, office) = (World::new(), Arc::new(FakeOffice::default()));
    let (a, b) = (world.person("A"), world.person("B"));
    a_moment(&a, &office);
    a_moment(&b, &office);
    a.list.ask(&b.link()).unwrap();
    b.list.ask(&a.link()).unwrap();
    let mails = [on(&a, &office), on(&b, &office)];
    mails.iter().for_each(Mail::look);
    wait_until("both are connected", || {
        mails.iter().for_each(Mail::look);
        a.knows(&b) && b.knows(&a)
    });
    assert!(a.list.requests().is_empty() && b.list.requests().is_empty());
}

#[test]
fn an_ended_link_is_said() {
    let (world, office) = (World::new(), Arc::new(FakeOffice::default()));
    let (you, rahul) = (world.person("You"), world.person("Rahul"));
    let old = you.link();
    you.list.new_link().unwrap();
    a_moment(&you, &office);
    rahul.list.ask(&old).unwrap();
    a_moment(&rahul, &office);
    assert!(rahul.list.waiting()[0].ended && you.list.requests().is_empty());
}

#[test]
fn without_the_service_letters_wait_or_go_straight_there() {
    let (world, office) = (World::new(), Arc::new(FakeOffice::default()));
    let (you, rahul, priya) = (world.person("You"), world.person("Rahul"), world.person("Priya"));
    for other in [&rahul, &priya] {
        other.list.ask(&you.link()).unwrap();
        other.send(&you);
        you.list.accept(&other.id()).unwrap();
        you.send(other);
    }
    office.down.store(true, Ordering::Relaxed);
    you.list.disconnect(&rahul.id()).unwrap(); // on, so it goes straight there
    you.list.disconnect(&priya.id()).unwrap(); // off
    let (list, id) = (rahul.list.clone(), rahul.id());
    let direct: Direct = Arc::new(move |letter| letter.to == id && list.receive(&letter.bytes()).is_ok());
    let mail = Mail::new(you.list.clone(), office.clone(), direct, unwatched());
    wait_until("Rahul knows, and it says the service is away", || {
        !rahul.knows(&you) && mail.problem() == Some(MailError::Failed)
    });
    assert_eq!(you.list.letters().len(), 1);
    a_moment_later(&office, &mail);
    wait_until("the rest is delivered", || you.list.letters().is_empty() && mail.problem().is_none());
}

fn a_moment_later(office: &FakeOffice, mail: &Mail) {
    office.down.store(false, Ordering::Relaxed);
    mail.look();
}

#[test]
fn a_mailbox_that_was_forgotten_is_made_again() {
    let (world, office) = (World::new(), Arc::new(FakeOffice::default()));
    let you = world.person("You");
    let mail = on(&you, &office);
    wait_until("it's open", || office.boxes.lock().unwrap().contains_key(&you.id()));
    office.boxes.lock().unwrap().clear();
    mail.look();
    wait_until("it's back", || office.boxes.lock().unwrap().contains_key(&you.id()));
    assert_eq!(mail.problem(), None);
}

/// Against the real one: `(cd service && npm run dev -- --port 8799)`.
#[test]
#[ignore = "needs service/ running on port 8799"]
fn the_real_service() {
    let office = Arc::new(HttpOffice::new("http://127.0.0.1:8799"));
    let world = World::new();
    let (you, rahul, late) = (world.person("You"), world.person("Rahul 🦀"), world.person("Late"));
    let yours = on(&you, &office);
    let look = |mail: &Mail| mail.look();
    rahul.list.ask(&you.link()).unwrap();
    wait_until("your mailbox is open", || office.waiting(&you.list.mailbox().unwrap().unwrap()).is_ok());
    let his = on(&rahul, &office);
    wait_until("the request is there", || {
        look(&yours);
        !you.list.requests().is_empty()
    });
    you.list.accept(&rahul.id()).unwrap();
    wait_until("they're connected", || {
        [&yours, &his].into_iter().for_each(look);
        rahul.knows(&you)
    });
    let old = you.link();
    you.list.new_link().unwrap();
    rahul.list.disconnect(&you.id()).unwrap();
    wait_until("and not any more", || {
        [&yours, &his].into_iter().for_each(look);
        !you.knows(&rahul)
    });
    wait_until("nothing is left there", || {
        look(&yours);
        office.waiting(&you.list.mailbox().unwrap().unwrap()) == Ok(vec![])
    });
    late.list.ask(&old).unwrap();
    let _late = on(&late, &office);
    wait_until("the old link has ended", || late.list.waiting()[0].ended);
    assert_eq!((yours.problem(), his.problem()), (None, None));
}
