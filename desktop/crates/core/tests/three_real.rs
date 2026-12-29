//! You, Rahul and Priya, each a whole PostLab with the real engine, link and iroh, and nothing in
//! between (SPEC-connections). You're connected with both, and they don't know of each other.
//!
//!     cargo test -p postlab-core --test three_real -- --ignored --nocapture
//!
//! Needs the internet, for iroh and the model.

mod common;
#[macro_use]
mod two;

use std::path::Path;
use std::time::Instant;

use postlab_core::app::DraftChange;
use postlab_core::connections::{Connections, Taken};
use postlab_core::identity::Id;
use postlab_core::jobs::TrainSettings;
use postlab_core::paths::AppPaths;
use postlab_core::settings::Page;
use postlab_core::view::HostView;
use two::*;

const STEPS: u32 = 4;

fn list(who: &PostLab) -> &Connections {
    who.app.connections()
}

fn id(who: &PostLab) -> Id {
    list(who).me_and_name().unwrap().0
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
#[ignore = "runs three real engines, and needs the internet"]
fn your_people_and_nobody_elses() {
    let start = Instant::now();
    let say = |what: &str| println!("{:6.1} s  {what}", start.elapsed().as_secs_f64());
    let named = |name: &str| {
        let postlab = open(false);
        list(&postlab).set_name(name).unwrap();
        postlab.app.show_page(Page::Network);
        postlab.app.set_sharing(true, true);
        postlab
    };
    let (you, rahul, priya) = (named("You"), named("Rahul"), named("Priya"));
    let all = [&you, &rahul, &priya];
    within(60, "all three are reachable", || {
        all.iter().all(|who| {
            shown!(who, Share).and_then(|share| share.reach).is_some_and(|r| r.text == "Reachable from anywhere")
        })
    });
    say("all three are reachable");

    let links = [you.app.invite().unwrap(), you.app.invite().unwrap()];
    for (name, friend, link) in [("Rahul", &rahul, &links[0]), ("Priya", &priya, &links[1])] {
        let pressed = Instant::now();
        if name == "Priya" {
            list(friend).connect(&links[0]).unwrap(); // the one that Rahul used
            within(20, "she's told", || list(friend).waiting()[0].failed == Some(Taken::Used));
            println!("  {:5.1} s  until Priya knows that a link was used", pressed.elapsed().as_secs_f64());
            assert!(hosts(friend).is_empty() && list(&you).connections().len() == 1);
        }
        let pressed = Instant::now();
        list(friend).connect(link).unwrap();
        within(20, "both are connected, and see each other's Mac", || {
            let there =
                |who: &PostLab, name: &str| hosts(who).iter().any(|h| h.name.starts_with(name) && h.can_take_jobs);
            there(&you, name) && there(friend, "You")
        });
        println!(
            "  {:5.1} s  from Connect to a Mac that {name} can use, and theirs for you",
            pressed.elapsed().as_secs_f64()
        );
    }
    say("both pressed their link");
    let ready = |who: &PostLab, count: usize| {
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
    within(5, "its owner turned it off", || hosts(&you).iter().any(|host| host.status == "Offline"));
    assert!(train(&you, || {}).starts_with(on));
    off.app.set_sharing(true, true);
    say("your runs went to both");

    // Rahul's run on your Mac: Priya sees that it's busy, and not whose or what it is.
    let place = train(&rahul, || {
        within(20, "Priya sees that it's busy", || hosts(&priya)[0].status == "Training");
        assert!(!hosts(&priya)[0].can_take_jobs);
        assert_eq!(you.share_title(), "In use");
    });
    assert!(place.starts_with("You"), "{place}");
    let run = rahul.job().session_id.unwrap();
    let macs = |who: &PostLab| id(who).to_string();
    for (mine, others) in [(&rahul, &priya), (&priya, &rahul)] {
        let name = if std::ptr::eq(others, &rahul) { "Rahul" } else { "Priya" };
        for secret in [macs(others), name.to_string()] {
            assert_eq!(files_with(&mine.dir.0, &secret), Vec::<String>::new(), "{secret}");
        }
    }
    assert_eq!(files_with(&priya.dir.0, &run), Vec::<String>::new());
    say("nothing of Rahul's reached Priya, or the other way round");

    list(&you).disconnect(&id(&priya)).unwrap();
    within(5, "Priya is gone, and knows", || hosts(&you).len() == 1 && hosts(&priya).is_empty());
    assert!(list(&priya).connections().is_empty());
    assert!(ready(&rahul, 1), "and Rahul noticed nothing");
    say("Priya is disconnected");
    for who in all {
        let sessions = AppPaths::new(&who.dir.0).support.join("host/sessions");
        let left = std::fs::read_dir(&sessions).map_or(0, |entries| entries.count());
        assert_eq!(left, 0, "left on a host");
        who.app.shut_down();
    }
}
