//! A friend's Mac that drops off the network and is then unplugged, in the middle of a real job, with
//! the real gateway, engine, link and iroh. The network drop is a frozen engine, and the power is
//! pretend. It's the only Mac, so the run waits for it, and must end as if nothing had happened.
//!
//!     cargo test -p postlab-core --test unplug_real -- --ignored --nocapture
//!
//! Needs the internet, and port 8791: quit PostLab first.

mod common;
#[macro_use]
mod two;

use std::time::{Duration, Instant};

use postlab_core::paths::AppPaths;
use two::*;

const STEPS: u32 = 16;

/// The run's losses by step, once it's done and finished.
fn run(host: &PostLab, renter: &PostLab, folder: &std::path::Path, disturb: bool) -> Vec<(u32, f64)> {
    let start = Instant::now();
    let say = |what: &str| println!("{:6.1} s  {what}", start.elapsed().as_secs_f64());
    let script = learn_chats(renter, folder, STEPS);
    if disturb {
        within(200, "step 3", || renter.job().step >= 3);
        host.freeze(true);
        let frozen = Instant::now();
        within(20, "the renter says it's out of reach", || !renter.job().notes.is_empty());
        say(&format!("no answer for {:.1} s: {}", frozen.elapsed().as_secs_f64(), renter.job().notes.concat()));
        assert!(renter.job().notes.concat().contains("Can't reach Asha's "));
        // Longer than iroh waits (30 s), so the connection breaks and the gateway has to try again.
        std::thread::sleep(Duration::from_secs(35).saturating_sub(frozen.elapsed()));
        host.freeze(false);
        say("it answers again");
        let step = renter.job().step;
        within(40, "it goes on", || renter.job().status == "Training" && renter.job().step > step);
        say("the job goes on");
        assert!(renter.job().notes.is_empty(), "{:?}", renter.job().notes); // nothing was lost
        within(200, "step 12", || renter.job().step >= 12);
        assert_eq!(host.share_title(), "In use");
        host.unplug(true);
        within(30, "the renter says it's waiting", || renter.job().status == "Waiting for a Mac");
        say(&format!("unplugged at step {}: {}", renter.job().step, renter.job().notes.concat()));
        within(10, "the host is paused", || host.share_title() == "Paused: on battery");
        std::thread::sleep(Duration::from_secs(8)); // it has asked at least once by now
        assert_eq!(renter.job().status, "Waiting for a Mac");
        host.unplug(false);
        say("plugged in");
        within(120, "it goes on", || renter.job().status == "Training");
        say("it goes on");
    }
    let job = ends_well(renter, folder, script, 600);
    assert_eq!(!job.moves.is_empty(), disturb, "{:?}", job.moves);
    say(&format!("done: loss {:?} -> {:?}", job.first_loss, job.loss));
    renter.app.finish_job(&job.id);
    within(30, "it's finished", || renter.job().result.is_some_and(|result| result.finished));
    within(5, "the host is free", || host.share_title() == "Ready for a job");
    let sessions = AppPaths::new(&host.dir.0).support.join("host/sessions");
    let left: Vec<_> = std::fs::read_dir(&sessions).unwrap().flatten().map(|entry| entry.file_name()).collect();
    // Finish deletes the session it ended with. An earlier one is deleted after a day (SPEC-gateway).
    assert_eq!(left.len(), usize::from(disturb), "left on the host: {left:?}");
    job.points
}

#[test]
#[ignore = "runs the real engine twice, and needs the internet"]
fn a_disturbed_run_ends_like_one_that_wasnt() {
    let (host, renter) = two();
    let folder = mine(&renter);
    let calm = run(&host, &renter, &folder, false);
    let disturbed = run(&host, &renter, &folder, true);
    host.app.shut_down();
    renter.app.shut_down();
    println!("not disturbed: {calm:?}\ndisturbed:     {disturbed:?}");
    assert_eq!((calm.len(), disturbed.len()), (STEPS as usize, STEPS as usize));
    // On an M2 there was no difference at all.
    assert!(calm.iter().zip(&disturbed).all(|(a, b)| a.0 == b.0 && (a.1 - b.1).abs() <= 1e-6 * a.1));
}
