//! Letters between Macs that are on and off, while the helper dies, answers get lost and somebody
//! lies.

mod common;
mod people;

use std::collections::HashMap;
use std::sync::{Arc, Mutex, Weak};
use std::thread;
use std::time::Duration;

use people::{connect, *};
use postlab_core::connections::Taken;
use postlab_core::identity::Id;
use postlab_core::mail::{Carrier, Mail, Post};

/// Between helpers. What's said over it arrives, unless it's told otherwise.
#[derive(Default)]
struct Net {
    macs: Mutex<HashMap<Id, Arc<Helper>>>,
}

/// A Mac's helper, without the program and the network.
struct Helper {
    net: Arc<Net>,
    me: Id,
    mail: Mutex<Option<Arc<Mail>>>,
    /// Whom this Mac lets in.
    knows: Box<dyn Fn(&Id) -> bool + Send + Sync>,
    asks: Mutex<Vec<(Id, u64, String, bool)>>,
    /// Strangers' messages that wait for an answer: whose, and by which number.
    strangers: Mutex<Vec<(Id, u64)>>,
    /// Everything it was asked to do.
    log: Mutex<Vec<String>>,
    /// Answers are lost on the way.
    deaf: Mutex<bool>,
    /// It can't save anything right now.
    later: Mutex<bool>,
}

impl Helper {
    fn tell(&self, post: Post) {
        if let Some(mail) = &*self.mail.lock().unwrap() {
            mail.take(post);
        }
    }

    fn is_on(&self) -> bool {
        self.mail.lock().unwrap().is_some()
    }

    fn other(&self, mac: &Id) -> Option<Arc<Self>> {
        self.net.macs.lock().unwrap().get(mac).filter(|other| other.is_on() && self.is_on()).cloned()
    }

    /// Goes on asking, as the real one does.
    fn knock(&self) {
        for (mac, n, sealed, _) in self.asks.lock().unwrap().clone() {
            if let Some(other) = self.other(&mac) {
                let mut strangers = other.strangers.lock().unwrap();
                strangers.push((self.me, n));
                other.tell(Post::Stranger { n: strangers.len() as u64 - 1, sealed });
            }
        }
    }

    fn count(&self, what: &str) -> usize {
        self.log.lock().unwrap().iter().filter(|done| done.starts_with(what)).count()
    }
}

impl Carrier for Helper {
    fn is_there(&self, mac: &Id) -> bool {
        self.other(mac).is_some_and(|other| (other.knows)(&self.me) && (self.knows)(mac))
    }
    fn send(&self, mac: &Id, n: u64, sealed: &str) {
        self.log.lock().unwrap().push(format!("send {mac}"));
        if self.is_there(mac) {
            self.other(mac).unwrap().tell(Post::Message { from: self.me, n, sealed: sealed.into() });
        }
    }
    fn ask(&self, mac: &Id, n: u64, sealed: &str, slowly: bool) {
        self.log.lock().unwrap().push(format!("ask {mac} {slowly}"));
        self.asks.lock().unwrap().push((*mac, n, sealed.into(), slowly));
    }
    fn stop_asking(&self, n: u64) {
        self.log.lock().unwrap().push("stop".into());
        self.asks.lock().unwrap().retain(|ask| ask.1 != n);
    }
    fn took(&self, mac: &Id, n: u64, how: Taken) {
        let how = if *self.later.lock().unwrap() { Taken::Later } else { how };
        if let Some(other) = self.other(mac).filter(|other| !*other.deaf.lock().unwrap()) {
            other.tell(Post::Took { from: self.me, n, how });
        }
    }
    fn answer(&self, n: u64, how: Taken) {
        let (mac, n) = self.strangers.lock().unwrap()[n as usize];
        let Some(other) = self.other(&mac).filter(|other| !*other.deaf.lock().unwrap()) else { return };
        if how != Taken::Later {
            let mut asks = other.asks.lock().unwrap();
            let before = asks.len();
            asks.retain(|ask| ask.1 != n);
            if asks.len() != before {
                other.tell(Post::Took { from: self.me, n, how });
            }
        }
    }
}

fn helper(net: &Arc<Net>, person: &Person) -> Arc<Helper> {
    let list = person.list.clone();
    let helper = Arc::new(Helper {
        net: net.clone(),
        me: person.mac(),
        mail: Mutex::default(),
        knows: Box::new(move |mac| list.people().contains_key(mac)),
        asks: Mutex::default(),
        strangers: Mutex::default(),
        log: Mutex::default(),
        deaf: Mutex::default(),
        later: Mutex::default(),
    });
    net.macs.lock().unwrap().insert(helper.me, helper.clone());
    helper
}

/// PostLab is opened.
fn on(person: &Person, helper: &Arc<Helper>) {
    let carrier: Weak<dyn Carrier> = Arc::<Helper>::downgrade(helper);
    let mail = Arc::new(Mail::new(person.list.clone(), carrier));
    mail.take(Post::Fresh);
    *helper.mail.lock().unwrap() = Some(mail);
}

/// PostLab is quit. What its helper was doing is over.
fn off(helper: &Helper) {
    *helper.mail.lock().unwrap() = None;
    helper.asks.lock().unwrap().clear();
}

/// Time goes by, with whoever is on.
fn a_while(net: &Net) {
    let all: Vec<_> = net.macs.lock().unwrap().values().cloned().collect();
    for _ in 0..20 {
        for helper in &all {
            helper.knock();
            if let Some(mail) = &*helper.mail.lock().unwrap() {
                mail.look();
            }
        }
        thread::sleep(Duration::from_millis(5));
    }
}

fn two() -> (World, Arc<Net>, [Person; 2], [Arc<Helper>; 2]) {
    let (world, net) = (World::new(), Arc::<Net>::default());
    let people = [world.person("You"), world.person("Rahul")];
    let helpers = [helper(&net, &people[0]), helper(&net, &people[1])];
    (world, net, people, helpers)
}

#[test]
fn pressed_while_the_other_is_off_it_finishes_by_itself() {
    let (_world, net, [you, rahul], [yours, his]) = two();
    let link = you.link();
    on(&rahul, &his);
    rahul.list.connect(&link).unwrap();
    a_while(&net);
    assert!(!rahul.knows(&you) && rahul.list.letters().len() == 1);
    on(&you, &yours);
    a_while(&net);
    assert!(rahul.knows(&you) && you.knows(&rahul));
    assert!(rahul.list.letters().is_empty() && you.list.letters().is_empty());
    assert_eq!((his.count("ask"), his.count("send")), (1, 0));
}

#[test]
fn whatever_is_said_while_the_other_is_off_arrives_months_later() {
    let (world, net, [you, rahul], [yours, his]) = two();
    connect(&rahul, &you);
    on(&you, &yours);
    you.list.set_name("Yours").unwrap();
    a_while(&net);
    assert_eq!((yours.count("send"), you.list.letters().len()), (0, 1)); // nobody is there to send it to
    world.pass(200 * 24 * 3600);
    on(&rahul, &his);
    a_while(&net);
    assert_eq!(rahul.list.connections()[0].card.name, "Yours");
    assert!(you.list.letters().is_empty());
    off(&his);
    you.list.disconnect(&rahul.id()).unwrap();
    a_while(&net);
    assert!(rahul.knows(&you) && !you.knows(&rahul));
    on(&rahul, &his);
    a_while(&net);
    assert!(!rahul.knows(&you) && you.list.letters().is_empty());
}

#[test]
fn an_answer_that_got_lost_changes_nothing() {
    let (_world, net, [you, rahul], [yours, his]) = two();
    on(&you, &yours);
    on(&rahul, &his);
    *his.deaf.lock().unwrap() = true;
    rahul.list.connect(&you.link()).unwrap();
    a_while(&net);
    assert!(you.knows(&rahul));
    *his.deaf.lock().unwrap() = false;
    a_while(&net);
    assert!(rahul.knows(&you) && you.list.connections().len() == 1);
    // The same once connected: it stays on the list, and goes again to a new helper.
    *yours.deaf.lock().unwrap() = true;
    you.list.set_name("Yours").unwrap();
    a_while(&net);
    assert_eq!((you.list.letters().len(), yours.count("send")), (1, 1));
    *yours.deaf.lock().unwrap() = false;
    yours.tell(Post::Fresh);
    a_while(&net);
    assert_eq!((you.list.letters().len(), yours.count("send")), (0, 2));
}

#[test]
fn a_mac_that_went_away_gets_it_again_when_its_back() {
    let (_world, net, [you, rahul], [yours, his]) = two();
    connect(&rahul, &you);
    on(&you, &yours);
    on(&rahul, &his);
    *yours.deaf.lock().unwrap() = true;
    you.list.set_name("Yours").unwrap();
    a_while(&net);
    *yours.deaf.lock().unwrap() = false;
    yours.tell(Post::Gone(rahul.mac()));
    yours.tell(Post::There(rahul.mac()));
    a_while(&net);
    assert!(you.list.letters().is_empty());
    assert_eq!(yours.count("send"), 2);
}

#[test]
fn they_go_one_after_another() {
    let (world, net, [you, rahul], [yours, his]) = two();
    let mini = world.fresh();
    let minis = helper(&net, &mini);
    connect(&rahul, &you);
    on(&you, &yours);
    on(&rahul, &his);
    on(&mini, &minis);
    you.list.add_mac().unwrap();
    mini.list.join(&you.list.mac_link().unwrap().0).unwrap();
    a_while(&net);
    assert!(!mini.list.is_main() && mini.list.everyone().len() == 1);
    assert!(rahul.list.people().contains_key(&mini.mac()));
    // From its first message on it lets the main Mac in, so the rest needs no asking.
    let asked = yours.count("ask");
    you.list.set_name("Two").unwrap();
    you.list.set_name("Three").unwrap();
    a_while(&net);
    assert_eq!((mini.list.name().as_str(), yours.count("ask")), ("Three", asked));
    assert!(you.list.letters().is_empty());
}

#[test]
fn only_the_mac_it_was_for_can_say_that_it_has_it() {
    let (world, net, [you, rahul], [yours, _his]) = two();
    let eve = world.person("Eve");
    connect(&rahul, &you);
    connect(&eve, &you);
    on(&you, &yours);
    you.list.disconnect(&rahul.id()).unwrap();
    a_while(&net);
    let n = yours.asks.lock().unwrap()[0].1;
    for how in [Taken::Saved, Taken::Ended] {
        yours.tell(Post::Took { from: eve.mac(), n, how });
    }
    a_while(&net);
    assert_eq!(you.letters_to(&rahul).len(), 1);
    assert!(you.knows(&eve));
}

#[test]
fn whats_taken_back_isnt_asked_any_more_and_whats_old_is_asked_slowly() {
    let (world, net, [you, rahul], [_yours, his]) = two();
    on(&rahul, &his);
    rahul.list.connect(&you.link()).unwrap();
    a_while(&net);
    rahul.list.stop_waiting(&you.id()).unwrap();
    a_while(&net);
    assert!(his.asks.lock().unwrap().is_empty() && his.count("stop") == 1);
    rahul.list.connect(&you.link()).unwrap();
    a_while(&net);
    assert!(!his.asks.lock().unwrap()[0].3);
    world.pass(8 * 24 * 3600);
    a_while(&net);
    let asks = his.asks.lock().unwrap();
    assert!(asks.len() == 1 && asks[0].3);
}

#[test]
fn whoever_says_later_isnt_asked_again_at_once() {
    let (_world, net, [you, rahul], [yours, his]) = two();
    connect(&rahul, &you);
    on(&you, &yours);
    on(&rahul, &his);
    *his.later.lock().unwrap() = true;
    you.list.set_name("Yours").unwrap();
    a_while(&net);
    assert_eq!((you.list.letters().len(), yours.count("send")), (1, 1));
}
