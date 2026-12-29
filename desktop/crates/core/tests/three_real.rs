//! You, Rahul and Priya, each a whole PostLab with the real engine, link and iroh, connected through
//! the real service on this Mac (SPEC-connections). You're connected with both, and they don't know
//! of each other.
//!
//!     (cd service && npx wrangler dev --port 8799)
//!     cargo test -p postlab-core --test three_real -- --ignored --nocapture
//!
//! Needs the internet, for iroh and the model.

mod common;
#[macro_use]
mod two;

use std::path::Path;
use std::sync::Arc;
use std::sync::atomic::{AtomicBool, Ordering};
use std::time::Instant;

use postlab_core::app::DraftChange;
use postlab_core::connections::{Asked, Connections, Letter, Mailbox};
use postlab_core::identity::Id;
use postlab_core::jobs::TrainSettings;
use postlab_core::mailbox::{HttpOffice, MailError, PostOffice};
use postlab_core::paths::AppPaths;
use postlab_core::settings::Page;
use postlab_core::view::HostView;
use two::*;

const STEPS: u32 = 4;

/// The service, until it's "down".
struct Service {
    office: HttpOffice,
    down: Arc<AtomicBool>,
}

impl Service {
    fn up(&self) -> Result<&HttpOffice, MailError> {
        if self.down.load(Ordering::SeqCst) { Err(MailError::Failed) } else { Ok(&self.office) }
    }
}

impl PostOffice for Service {
    fn open(&self, mailbox: &Mailbox) -> Result<(), MailError> {
        self.up()?.open(mailbox)
    }
    fn waiting(&self, mailbox: &Mailbox) -> Result<Vec<(u64, Vec<u8>)>, MailError> {
        self.up()?.waiting(mailbox)
    }
    fn fetched(&self, mailbox: &Mailbox, through: u64) -> Result<(), MailError> {
        self.up()?.fetched(mailbox, through)
    }
    fn leave(&self, letter: &Letter) -> Result<(), MailError> {
        self.up()?.leave(letter)
    }
}

fn list(who: &PostLab) -> &Connections {
    who.app.connections().unwrap()
}

fn id(who: &PostLab) -> Id {
    list(who).mailbox().unwrap().unwrap().id()
}

fn hosts(who: &PostLab) -> Vec<HostView> {
    shown!(who, Hosts).unwrap_or_default()
}

/// Every file of this PostLab that has `text` in it.
fn files_with(folder: &Path, text: &str) -> Vec<String> {
    let mut found = Vec::new();
    for entry in std::fs::read_dir(folder).into_iter().flatten().flatten() {
        let path = entry.path();
        if entry.file_type().is_ok_and(|kind| kind.is_dir()) {
            found.extend(files_with(&path, text));
        } else if std::fs::read(&path).is_ok_and(|b| b.windows(text.len()).any(|part| part == text.as_bytes())) {
            found.push(path.display().to_string());
        }
    }
    found
}

/// A short run, wherever PostLab sends it. Gives whose Mac it was.
fn train(who: &PostLab, meanwhile: impl FnOnce()) -> String {
    let start = Instant::now();
    let before = shown!(who, Job).flatten().map(|job| job.id);
    who.app.show_page(Page::NewJob);
    who.app.use_sample();
    let settings = TrainSettings { steps: STEPS, ..TrainSettings::default() };
    who.app.change_draft(DraftChange { settings: Some(settings), ..DraftChange::default() });
    within(60, "Train is on", || shown!(who, Draft).is_some_and(|draft| draft.missing.is_none()));
    who.app.train();
    within(60, "the run is open", || shown!(who, Job).flatten().is_some_and(|job| Some(job.id) != before));
    within(200, "it trains", || who.job().step >= 1 || !who.job().running);
    meanwhile();
    within(200, "the run is over", || !who.job().running);
    let job = who.job();
    assert!(job.done && job.has_adapter, "{:?} {:?}", job.failure, job.notes);
    who.app.finish_job(&job.id);
    within(30, "it's finished", || who.job().result.is_some_and(|result| result.finished));
    println!("  {:5.1} s  {} steps on {}", start.elapsed().as_secs_f64(), job.step, job.host_name);
    job.host_name
}

#[test]
#[ignore = "runs three real engines, and needs the internet and service/ on port 8799"]
fn your_people_and_nobody_elses() {
    let down = Arc::new(AtomicBool::new(false));
    let start = Instant::now();
    let say = |what: &str| println!("{:6.1} s  {what}", start.elapsed().as_secs_f64());
    let open = |name: &str| {
        let office = HttpOffice::new("http://127.0.0.1:8799");
        let postlab = open_with(false, Some(Arc::new(Service { office, down: down.clone() })));
        list(&postlab).set_name(name).unwrap();
        postlab.app.begin(Page::Hosts, true);
        postlab
    };
    let (you, rahul, priya) = (open("You"), open("Rahul"), open("Priya"));
    let all = [&you, &rahul, &priya];
    within(60, "all three are reachable", || {
        all.iter().all(|who| {
            shown!(who, Share).and_then(|share| share.reach).is_some_and(|r| r.text == "Reachable from anywhere")
        })
    });
    say("all three are reachable");

    let link = format!("https://example.test/connect#{}", list(&you).link().unwrap());
    let look = || all.iter().for_each(|who| who.app.look_for_letters());
    for (name, friend) in [("Rahul", &rahul), ("Priya", &priya)] {
        let asked = list(friend).ask(&link).unwrap();
        assert!(matches!(asked, Asked::Waiting), "{name}");
        within(30, "the request is there", || {
            look();
            std::thread::sleep(std::time::Duration::from_millis(200));
            list(&you).requests().iter().any(|request| request.card.name == name)
        });
        assert_eq!(list(&you).requests()[0].number, list(friend).waiting()[0].number);
        assert!(hosts(friend).is_empty(), "nothing before Accept");
        list(&you).accept(&id(friend)).unwrap();
    }
    say("both asked, and you accepted");
    let ready = |who: &PostLab, count: usize| {
        look();
        std::thread::sleep(std::time::Duration::from_millis(200));
        let hosts = hosts(who);
        hosts.len() == count && hosts.iter().all(|host| host.can_take_jobs)
    };
    within(60, "you have two Macs, and they have yours", || ready(&you, 2) && ready(&rahul, 1) && ready(&priya, 1));
    let names = |who: &PostLab| hosts(who).into_iter().map(|host| host.name).collect::<Vec<_>>();
    say(&format!("you: {:?}, Rahul: {:?}, Priya: {:?}", names(&you), names(&rahul), names(&priya)));

    // To either, by itself: once the first one's Mac is off, to the other.
    let first = train(&you, || {});
    let (off, on) = if first.starts_with("Rahul") { (&rahul, "Priya") } else { (&priya, "Rahul") };
    off.app.set_sharing(false, true);
    within(30, "its owner turned it off", || {
        look();
        std::thread::sleep(std::time::Duration::from_millis(200));
        hosts(&you).iter().any(|host| host.status == "Not lending")
    });
    assert!(train(&you, || {}).starts_with(on));
    off.app.set_sharing(true, true);
    say("your runs went to both");

    // Rahul's run on your Mac: Priya sees that it's busy, and not whose or what it is.
    let place = train(&rahul, || {
        within(20, "Priya sees that it's busy", || hosts(&priya)[0].status.starts_with("Busy"));
        assert!(!hosts(&priya)[0].can_take_jobs);
        assert_eq!(you.share_title(), "Working on a friend's job");
    });
    assert!(place.starts_with("You"), "{place}");
    let run = rahul.job().session_id.unwrap();
    let macs = |who: &PostLab| list(who).mailbox().unwrap().unwrap().id().to_string();
    for (mine, others) in [(&rahul, &priya), (&priya, &rahul)] {
        let name = if std::ptr::eq(others, &rahul) { "Rahul" } else { "Priya" };
        for secret in [macs(others), name.to_string()] {
            assert_eq!(files_with(&mine.dir.0, &secret), Vec::<String>::new(), "{secret}");
        }
    }
    assert_eq!(files_with(&priya.dir.0, &run), Vec::<String>::new());
    say("nothing of Rahul's reached Priya, or the other way round");

    // Without the service, everything but new people.
    down.store(true, Ordering::SeqCst);
    within(60, "your Macs are still there", || ready(&you, 2));
    train(&you, || {});
    list(&you).disconnect(&id(&priya)).unwrap();
    within(30, "Priya is gone, and knows", || hosts(&you).len() == 1 && hosts(&priya).is_empty());
    assert!(list(&priya).connections().is_empty());
    assert!(ready(&rahul, 1), "and Rahul noticed nothing");
    say("the service was down: a run, and disconnecting, straight to the Mac");
    for who in all {
        let sessions = AppPaths::new(&who.dir.0).support.join("host/sessions");
        let left = std::fs::read_dir(&sessions).map_or(0, |entries| entries.count());
        assert_eq!(left, 0, "left on a host");
        who.app.shut_down();
    }
}
