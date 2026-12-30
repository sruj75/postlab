//! Training from code, as a user has it: a recipe and an unchanged script, on a friend's Mac, with
//! the real gateway, engine, link and iroh. The friend's Mac drops off the network and the recipe
//! is killed, and it must end as if nothing had happened.
//!
//!     cargo test -p postlab-core --test scripts_real -- --ignored --nocapture
//!
//! Needs the internet, and port 8791: quit PostLab first.

mod common;
#[macro_use]
mod two;

use std::path::{Path, PathBuf};
use std::process::{Command, Output};
use std::time::{Duration, Instant};

use common::connect;
use postlab_core::paths::AppPaths;
use postlab_core::settings::Page;
use postlab_core::view::*;
use two::*;

const STEPS: u32 = 12;
const SCRIPT_STEPS: u32 = 8;

/// Losses by step.
type Losses = Vec<(u32, f64)>;

/// The Python on the page for users, so what it says is what's tested.
fn from_the_docs(number: usize) -> String {
    let page = include_str!("../../../../docs/training-from-code.md");
    page.split("```python\n").nth(number).unwrap().split("```").next().unwrap().to_owned()
}

/// Questions with answers, one per line, as the page describes them.
fn chats() -> Vec<String> {
    let chats = include_str!("../../../../python/src/postlab/recipes/data/pirate_toy.jsonl");
    let row = |line: &str| {
        let chat: serde_json::Value = serde_json::from_str(line).unwrap();
        let says = |i: usize| chat["messages"][i]["content"].clone();
        serde_json::json!({"prompt": says(0), "completion": says(1)}).to_string()
    };
    chats.lines().filter(|line| line.matches("\"role\"").count() == 2).map(row).collect()
}

/// What the user does in a terminal.
fn terminal(renter: &PostLab, folder: &Path, args: &[&str]) -> Command {
    let mut command = Command::new(&renter.python);
    command.args(args).current_dir(folder).env_clear().envs(&renter.env);
    command
}

fn said(output: &Output) -> String {
    String::from_utf8_lossy(&output.stdout).into_owned() + &String::from_utf8_lossy(&output.stderr)
}

fn open_job(renter: &PostLab) -> Option<JobView> {
    shown!(renter, Job).flatten().map(|job| *job)
}

/// The friend's Mac drops off the network, and then the recipe's process is killed.
fn disturb(renter: &PostLab, host: &PostLab, id: &str, say: &dyn Fn(&str)) {
    let name = renter.job().id;
    within(300, "step 3", || renter.job().step >= 3);
    host.freeze(true);
    say(&format!("the friend's Mac is gone at step {}", renter.job().step));
    // Longer than iroh waits (30 s), so the connection breaks.
    std::thread::sleep(Duration::from_secs(35));
    say(&format!("the page says: {}, {:?}", renter.job().status, renter.job().notes));
    host.freeze(false);
    let step = renter.job().step;
    within(60, "it goes on", || renter.job().step > step);
    say("it's back, and the run goes on");
    within(300, "step 6", || renter.job().step >= 6);
    let run = AppPaths::new(&renter.dir.0).rent_runs().join(id);
    let pid: i32 = std::fs::read_to_string(run.join("pid")).unwrap().trim().parse().unwrap();
    assert_eq!(unsafe { libc::kill(pid, libc::SIGKILL) }, 0);
    say(&format!("its process is killed at step {}", renter.job().step));
    within(60, "it can carry on", || !renter.job().running && renter.job().carry_on.is_some_and(|c| c.can));
    say(&format!("the page says: {}. {}", renter.job().status, renter.job().carry_on.unwrap().text));
    renter.app.continue_job(&name).unwrap();
    say("Continue");
    within(120, "it carries on", || renter.job().running);
    assert_eq!(renter.job().id, name, "on the same page");
}

/// A recipe's losses by step, once its adapter is here.
fn recipe(renter: &PostLab, folder: &Path, meanwhile: impl FnOnce(&str, &dyn Fn(&str))) -> (Losses, Losses) {
    let start = Instant::now();
    let say = |what: &str| println!("{:6.1} s  {what}", start.elapsed().as_secs_f64());
    let before = open_job(renter).map(|job| job.id);
    let launched = terminal(renter, folder, &["recipe.py"]).output().unwrap();
    assert!(launched.status.success(), "{}", said(&launched));
    let id = String::from_utf8_lossy(&launched.stdout).trim().lines().last().unwrap().to_owned();
    say(&format!("launch() is back: {id}"));
    // Long before it has a Mac: its process still loads its libraries and the examples.
    within(2, "the run is open, with its name", || {
        open_job(renter).is_some_and(|job| Some(&job.id) != before.as_ref() && job.name.is_some())
    });
    say("it's in the app");
    let name = renter.job().id;
    meanwhile(&id, &say);
    within(400, "it's over", || !renter.job().running);
    let job = renter.job();
    if !job.done {
        let paths = AppPaths::new(&renter.dir.0);
        for log in [
            paths.rent_jobs().join(&name).join("progress.jsonl"),
            paths.rent_runs().join(&id).join("run.log"),
            paths.log("postlab.gateway"),
        ] {
            let text = std::fs::read_to_string(&log).unwrap_or_else(|e| e.to_string());
            let last: Vec<_> = text.lines().rev().take(25).collect();
            println!("{}:\n{}", log.display(), last.into_iter().rev().collect::<Vec<_>>().join("\n"));
        }
    }
    assert!(job.done, "{} {:?} {:?}", job.status, job.failure, job.notes);
    assert_eq!((job.step, job.total_steps, job.recipe_run.as_deref()), (STEPS, Some(STEPS), Some(id.as_str())));
    say(&format!("done: loss {:?} -> {:?}, held out {:?}", job.first_loss, job.loss, job.held_out));
    adapter_is_here(renter, &name);
    (job.points, job.held_out)
}

fn adapter_is_here(renter: &PostLab, id: &str) {
    let adapter = AppPaths::new(&renter.dir.0).rent_jobs().join(id).join("adapter");
    for file in ["adapter_model.safetensors", "adapter_config.json"] {
        assert!(adapter.join(file).metadata().is_ok_and(|about| about.len() > 0), "{file} of {id}");
    }
}

/// An unchanged script, started with `postlab start`.
fn script(renter: &PostLab, folder: &Path) {
    let few = &chats()[..4 * SCRIPT_STEPS as usize];
    std::fs::write(folder.join("my-chats.jsonl"), few.join("\n")).unwrap();
    let before = renter.job().id;
    let start = Instant::now();
    let mut command = terminal(renter, folder, &["-m", "postlab.training.cli", "start", "script.py"]);
    let running = std::thread::spawn(move || command.output().unwrap());
    within(200, "the script's run is open", || renter.job().id != before);
    println!("{:6.1} s  the script's run is in the app", start.elapsed().as_secs_f64());
    let output = running.join().unwrap();
    println!("{:6.1} s  the script is through: {}", start.elapsed().as_secs_f64(), said(&output));
    assert!(output.status.success() && !said(&output).contains("Warning"));
    within(60, "its run is over", || !renter.job().running);
    let job = renter.job();
    assert!(job.done && job.is_code && job.recipe_run.is_none(), "{} {:?}", job.status, job.failure);
    assert_eq!((job.step, job.total_steps), (SCRIPT_STEPS, None)); // only the script knew how many
    assert!(job.loss < job.first_loss, "{:?} -> {:?}", job.first_loss, job.loss);
    assert!(job.time.is_some(), "where its time went");
    adapter_is_here(renter, &job.id);
}

/// A folder with chats and a short recipe.
fn mine(renter: &PostLab) -> PathBuf {
    let folder = renter.dir.join("mine");
    std::fs::create_dir_all(&folder).unwrap();
    std::fs::write(folder.join("my-chats.jsonl"), chats().join("\n")).unwrap();
    let short = "recipes.Chat(num_rollout=12, global_batch_size=4, save_interval=4, eval_interval=6)";
    let code = from_the_docs(1).replace("recipes.Chat()", short) + "print(run.training_run_id)\n";
    assert!(code.contains(short));
    std::fs::write(folder.join("recipe.py"), code).unwrap();
    folder
}

fn assert_same(calm: &(Losses, Losses), disturbed: &(Losses, Losses)) {
    println!("not disturbed: {calm:?}\ndisturbed:     {disturbed:?}");
    let same = |a: &[(u32, f64)], b: &[(u32, f64)]| {
        a.len() == b.len() && a.iter().zip(b).all(|(a, b)| a.0 == b.0 && (a.1 - b.1).abs() <= 1e-6 * a.1)
    };
    assert_eq!(calm.0.len(), STEPS as usize);
    assert!(same(&calm.0, &disturbed.0) && same(&calm.1, &disturbed.1));
}

#[test]
#[ignore = "runs the real engine, and needs the internet and port 8791"]
fn a_recipe_and_a_script_train_on_a_friends_mac() {
    let (host, renter) = two();
    within(60, "scripts can connect", || shown!(renter, App).is_some_and(|app| app.scripts.ready));
    let folder = mine(&renter);
    let code = from_the_docs(2).replace("from postlab import", "from tinker import");
    std::fs::write(folder.join("script.py"), code).unwrap();

    let calm = recipe(&renter, &folder, |_, _| ());
    let data = std::fs::read(folder.join("my-chats.jsonl")).unwrap();
    script(&renter, &folder);
    std::fs::write(folder.join("my-chats.jsonl"), data).unwrap();
    let disturbed = recipe(&renter, &folder, |id, say| disturb(&renter, &host, id, say));
    host.app.shut_down();
    renter.app.shut_down();
    assert_same(&calm, &disturbed);
}

/// (SPEC-movable-runs) Two friends. The one whose Mac has the run quits PostLab in the middle.
#[test]
#[ignore = "runs two real engines, and needs the internet and port 8791"]
fn a_recipe_goes_on_at_another_friends_mac() {
    let (asha, renter) = two();
    let ben = open(false);
    ben.app.set_name("Ben").unwrap();
    ben.app.show_page(Page::Share);
    ben.app.set_sharing(true, true);
    connect(ben.app.connections(), renter.app.connections());
    let macs = || shown!(renter, Hosts).unwrap_or_default().iter().filter(|host| host.can_take_jobs).count();
    within(60, "both are there", || macs() == 2);
    let folder = mine(&renter);
    let calm = recipe(&renter, &folder, |_, _| ());
    let moved = recipe(&renter, &folder, |_, say| {
        within(300, "step 6", || renter.job().step >= 6);
        let first = renter.job().host_name;
        say(&format!("{first} quits at step {}", renter.job().step));
        let (gone, stays) = if first.starts_with("Asha") { (&asha, "Ben") } else { (&ben, "Asha") };
        gone.app.shut_down();
        within(60, "the page says so", || !renter.job().notes.is_empty());
        say(&format!("the page says: {}, {:?}", renter.job().status, renter.job().notes));
        within(240, "it goes on at the other one", || renter.job().moves.len() == 1);
        assert!(renter.job().host_name.starts_with(stays));
        say(&format!("it's at {}: {:?}", renter.job().host_name, renter.job().notes));
    });
    for postlab in [&asha, &ben, &renter] {
        postlab.app.shut_down();
    }
    assert_same(&calm, &moved);
}
