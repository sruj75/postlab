//! A friend's Mac that drops off the network and is then unplugged, in the middle of a real job, with
//! the real engine, link, iroh and recipe. The network drop is a frozen engine, and the power is
//! pretend. The job must end as if nothing had happened.
//!
//!     cargo test -p postlab-core --test unplug_real -- --ignored --nocapture
//!
//! Needs the internet.

mod common;
#[macro_use]
mod two;

use std::time::{Duration, Instant};

use postlab_core::app::DraftChange;
use postlab_core::jobs::TrainSettings;
use postlab_core::paths::AppPaths;
use postlab_core::settings::Page;
use two::*;

const STEPS: u32 = 16;

/// The job's losses by step, once it's done and finished.
fn run(host: &PostLab, renter: &PostLab, disturb: bool) -> Vec<(u32, f64)> {
    let start = Instant::now();
    let say = |what: &str| println!("{:6.1} s  {what}", start.elapsed().as_secs_f64());
    renter.app.show_page(Page::NewJob);
    renter.app.use_sample();
    let settings = TrainSettings { steps: STEPS, ..TrainSettings::default() };
    renter.app.change_draft(DraftChange { settings: Some(settings), ..DraftChange::default() });
    within(60, "Train is on", || shown!(renter, Draft).is_some_and(|draft| draft.missing.is_none()));
    renter.app.train();
    within(60, "the job is open", || shown!(renter, Job).flatten().is_some_and(|job| job.running));
    if disturb {
        within(200, "step 3", || renter.job().step >= 3);
        host.freeze(true);
        let frozen = Instant::now();
        within(20, "the renter says it's out of reach", || renter.job().status == "Waiting");
        say(&format!("no answer for {:.1} s: {}", frozen.elapsed().as_secs_f64(), renter.job().notes.concat()));
        assert!(renter.job().notes.concat().contains("Can't reach Studio right now"));
        // Longer than iroh waits (30 s), so the connection breaks and the recipe has to try again.
        std::thread::sleep(Duration::from_secs(35).saturating_sub(frozen.elapsed()));
        host.freeze(false);
        say("it answers again");
        let step = renter.job().step;
        within(40, "it goes on", || renter.job().status == "Training" && renter.job().step > step);
        say("the job goes on");
        assert!(renter.job().notes.is_empty(), "{:?}", renter.job().notes); // nothing was lost
        within(200, "step 12", || renter.job().step >= 12);
        assert_eq!(host.share_title(), "Working on a friend's job");
        host.unplug(true);
        within(30, "the renter says it's waiting", || renter.job().status == "Waiting");
        let note = renter.job().notes.concat();
        say(&format!("unplugged at step {}: {note}", renter.job().step));
        assert!(note.contains("this carries on from step 10 by itself"), "{note}");
        within(10, "the host is paused", || host.share_title() == "Paused: on battery");
        std::thread::sleep(Duration::from_secs(8)); // it has asked at least once by now
        assert_eq!(renter.job().status, "Waiting");
        host.unplug(false);
        say("plugged in");
        within(60, "it carries on", || renter.job().status == "Training");
        say("carries on");
    }
    within(200, "the job is over", || !renter.job().running);
    let job = renter.job();
    assert!(job.done, "{:?}", job.failure);
    assert_eq!(job.notes.iter().any(|note| note.contains("resumed from step 10")), disturb, "{:?}", job.notes);
    within(5, "the host knows it's done", || host.share_title() == "Done: waiting for your friend to finish");
    say(&format!("done: loss {:?} -> {:?}", job.first_loss, job.loss));
    renter.app.finish_job(&job.id);
    within(30, "it's finished", || renter.job().result.is_some_and(|result| result.finished));
    within(5, "the host is free", || host.share_title() == "Ready for a job");
    let sessions = AppPaths::new(&host.dir.0).support.join("host/sessions");
    let left: Vec<_> = std::fs::read_dir(&sessions).unwrap().flatten().map(|entry| entry.file_name()).collect();
    assert!(left.is_empty(), "left on the host: {left:?}");
    job.points
}

#[test]
#[ignore = "runs the real engine twice, and needs the internet"]
fn a_disturbed_job_ends_like_one_that_wasnt() {
    let (host, renter) = two();
    let calm = run(&host, &renter, false);
    let disturbed = run(&host, &renter, true);
    host.app.shut_down();
    renter.app.shut_down();
    println!("not disturbed: {calm:?}\ndisturbed:     {disturbed:?}");
    assert_eq!((calm.len(), disturbed.len()), (STEPS as usize, STEPS as usize));
    // As close as the recipe's own tests ask on the small model. On an M2 there was no difference at all.
    assert!(calm.iter().zip(&disturbed).all(|(a, b)| a.0 == b.0 && (a.1 - b.1).abs() <= 1e-6 * a.1));
}
