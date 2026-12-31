//! Training from code, as a user has it: the scripts in `examples/` and the one in the docs, on a
//! friend's Mac, with the real gateway, engine, link and iroh. The friend's Mac drops off the network
//! and the script is killed, and it must end as if nothing had happened.
//!
//!     cargo test -p postlab-core --test scripts_real -- --ignored --nocapture
//!
//! Needs the internet, and port 8791: quit PostLab first.

mod common;
#[macro_use]
mod two;

use std::path::{Path, PathBuf};
use std::process::Child;
use std::time::{Duration, Instant};

use common::connect;
use postlab_core::paths::AppPaths;
use postlab_core::settings::Page;
use postlab_core::view::*;
use two::*;

const STEPS: u32 = 12;
const SCRIPT_STEPS: u32 = 8;

/// The loss by step, and on the examples that are held back.
type Losses = (Vec<(u32, f64)>, Vec<(u32, f64)>);

/// The script on the page for users, so what it says is what's tested.
fn from_the_docs() -> String {
    let page = include_str!("../../../../docs/training-from-code.md");
    let mut blocks = page.split("```python\n").skip(1).filter_map(|rest| rest.split("```").next());
    blocks.find(|code| code.contains("my-chats.jsonl") && code.contains("optim_step")).unwrap().to_owned()
}

fn open_job(renter: &PostLab) -> Option<JobView> {
    shown!(renter, Job).flatten().map(|job| *job)
}

/// The friend's Mac drops off the network, and then the script is killed. Its losses until the last state it saved.
fn disturb(renter: &PostLab, host: &PostLab, script: &mut Child, say: &dyn Fn(&str)) -> Losses {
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
    let state = renter.dir.join("mine/my-chats.state.json");
    within(300, "a state is saved", || state.exists() && renter.job().step >= 6);
    script.kill().unwrap();
    script.wait().unwrap();
    let saved: serde_json::Value = serde_json::from_slice(&std::fs::read(state).unwrap()).unwrap();
    say(&format!("the script is killed at step {}. It saved step {}", renter.job().step, saved["step"]));
    within(180, "the page says that it's over", || !renter.job().running);
    say(&format!("the page says: {}", renter.job().status));
    let (job, until) = (renter.job(), saved["step"].as_u64().unwrap() as u32);
    (job.points.into_iter().filter(|(step, _)| *step <= until).collect(), job.held_out)
}

/// `chat.py`'s losses, once its adapter is here.
fn learns(renter: &PostLab, folder: &Path, steps: u32, meanwhile: impl FnOnce(&mut Child, &dyn Fn(&str))) -> Losses {
    let start = Instant::now();
    let say = |what: &str| println!("{:6.1} s  {what}", start.elapsed().as_secs_f64());
    let mut script = learn_chats(renter, folder, steps);
    say("it's in the app");
    meanwhile(&mut script, &say);
    if script.try_wait().unwrap().is_some_and(|code| !code.success()) {
        script = learn_chats(renter, folder, steps); // the same command again
        say("started again");
    }
    let job = ends_well(renter, folder, script, 900.max(u64::from(steps) * 40));
    assert_eq!((job.step, job.total_steps), (steps, Some(steps)));
    say(&format!("done: loss {:?} -> {:?}, held back {:?}", job.first_loss, job.loss, job.held_out));
    adapter_is_here(renter, &job.id);
    (job.points, job.held_out)
}

/// The end of each log of the open job.
fn show_logs(renter: &PostLab) {
    let (paths, Some(job)) = (AppPaths::new(&renter.dir.0), open_job(renter)) else { return };
    let mut logs = vec![paths.rent_jobs().join(&job.id).join("progress.jsonl")];
    logs.extend([
        renter.dir.join("mine/said.txt"),
        renter.dir.join("postlab.gateway.log"),
        paths.log("postlab.gateway"),
    ]);
    for log in logs {
        let text = std::fs::read_to_string(&log).unwrap_or_else(|e| e.to_string());
        let last: Vec<_> = text.lines().rev().take(25).collect();
        println!("{}:\n{}", log.display(), last.into_iter().rev().collect::<Vec<_>>().join("\n"));
    }
}

fn adapter_is_here(renter: &PostLab, id: &str) {
    let adapter = AppPaths::new(&renter.dir.0).rent_jobs().join(id).join("adapter");
    for file in ["adapter_model.safetensors", "adapter_config.json"] {
        assert!(adapter.join(file).metadata().is_ok_and(|about| about.len() > 0), "{file} of {id}");
    }
}

/// The model before and after the run that's open, side by side. The run has left the host, so the first question
/// loads the model again.
fn try_it(renter: &PostLab, host: &PostLab) {
    renter.app.open_chat(&renter.job().id).unwrap();
    renter.app.ask_both("Where be the treasure?");
    renter.app.ask_both("What is the capital of France?");
    let asked = || shown!(renter, Chat).flatten().map(|chat| chat.exchanges).unwrap_or_default();
    within(180, "both are answered", || asked().len() == 2 && asked().iter().all(|asked| !asked.is_waiting()));
    for asked in asked() {
        let answered = |text: &Option<String>| text.as_ref().is_some_and(|text| !text.is_empty());
        assert!(asked.problem.is_none() && answered(&asked.base) && answered(&asked.finetuned), "{asked:?}");
    }
    renter.app.close_chat();
    within(60, "the host is free again", || host.share_title() == "Ready for a job");
}

/// An unchanged script.
fn script(renter: &PostLab, folder: &Path) {
    let data = std::fs::read(folder.join("my-chats.jsonl")).unwrap();
    std::fs::write(folder.join("my-chats.jsonl"), chats()[..4 * SCRIPT_STEPS as usize].join("\n")).unwrap();
    std::fs::write(folder.join("script.py"), from_the_docs().replace("from postlab import", "from tinker import"))
        .unwrap();
    let running = start(renter, folder, &["script.py"]);
    let job = ends_well(renter, folder, running, 600);
    std::fs::write(folder.join("my-chats.jsonl"), data).unwrap();
    println!("the script in the docs said: {}", said(folder));
    assert!(!said(folder).contains("Warning"));
    assert_eq!((job.step, job.total_steps), (SCRIPT_STEPS, None)); // only the script knew how many
    assert!(job.loss < job.first_loss, "{:?} -> {:?}", job.first_loss, job.loss);
    assert!(job.time.is_some(), "where its time went");
    adapter_is_here(renter, &job.id);
}

/// `apart`: 0.01 is 1%. On one chip they're the same. Between Macs of GitHub's, rounding differs, and it's never known
/// at which step a second one joins, also in the run that nobody disturbs. A step more or less would be 10% and more.
fn assert_same(calm: &Losses, disturbed: &Losses, apart: f64) {
    println!("not disturbed: {calm:?}\ndisturbed:     {disturbed:?}");
    let same = |a: &[(u32, f64)], b: &[(u32, f64)]| {
        a.len() == b.len() && a.iter().zip(b).all(|(a, b)| a.0 == b.0 && (a.1 - b.1).abs() <= apart * a.1)
    };
    assert!(calm.0.len() >= STEPS as usize);
    assert!(same(&calm.0, &disturbed.0) && same(&calm.1, &disturbed.1));
}

#[test]
#[ignore = "runs the real engine, and needs the internet and port 8791"]
fn a_friends_mac_trains_your_scripts() {
    let (host, renter) = two();
    let folder = mine(&renter);
    let calm = learns(&renter, &folder, STEPS, |_, _| ());
    try_it(&renter, &host);
    script(&renter, &folder);
    let mut before = Losses::default();
    let after = learns(&renter, &folder, STEPS, |script, say| before = disturb(&renter, &host, script, say));
    host.app.shut_down();
    renter.app.shut_down();
    assert!(!before.0.is_empty() && after.0.len() < STEPS as usize, "it went on, and didn't start over");
    assert_same(&calm, &([before.0, after.0].concat(), [before.1, after.1].concat()), 1e-6);
}

/// (SPEC-movable-runs) Two friends. The one whose Mac has the run quits PostLab in the middle.
#[test]
#[ignore = "runs two real engines, and needs the internet and port 8791"]
fn a_run_goes_on_at_another_friends_mac() {
    let (asha, renter) = two();
    let ben = open(false);
    ben.app.set_name("Ben").unwrap();
    ben.app.show_page(Page::Share);
    ben.app.set_sharing(true, true);
    connect(ben.app.connections(), renter.app.connections());
    let macs = || shown!(renter, Hosts).unwrap_or_default().iter().filter(|host| host.can_take_jobs).count();
    within(60, "both are there", || macs() == 2);
    let folder = mine(&renter);
    let calm = learns(&renter, &folder, STEPS, |_, _| ());
    let moved = learns(&renter, &folder, STEPS, |_, say| {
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
    assert_same(&calm, &moved, 1e-6);
}

#[test]
#[ignore = "runs the real engine, and needs the internet and port 8791"]
fn a_script_learns_from_its_answers() {
    let (host, renter) = two();
    learns_from_answers(&renter, &mine(&renter), 1);
    host.app.shut_down();
    renter.app.shut_down();
}

/// (SPEC-shared-batches) Two friends, and one run of yours. Both use this Mac's GPU, so it gains nothing here.
#[test]
#[ignore = "runs two real engines, and needs the internet and port 8791"]
fn two_friends_macs_train_one_run() {
    let (asha, renter) = two();
    let ben = open(false);
    ben.app.set_name("Ben").unwrap();
    ben.app.show_page(Page::Share);
    ben.app.set_sharing(true, true);
    connect(ben.app.connections(), renter.app.connections());
    let macs = || shown!(renter, Hosts).unwrap_or_default().iter().filter(|host| host.can_take_jobs).count();
    within(60, "both are there", || macs() == 2);
    let folder = mine(&renter);
    let team = trains_together(&renter, &folder, "Qwen/Qwen3-0.6B", (7, 24, 40));
    println!("{team:?}");
    for postlab in [&asha, &ben, &renter] {
        postlab.app.shut_down();
    }
    assert_eq!(team.unwrap().macs.len(), 2);
}

// (docs/cloud-macs.md) Your Mac asks, and two others lend, First and Second. With `POSTLAB_LINKS`, a folder with invite
// links of each, they're GitHub's. Without it, they're two more PostLabs on this Mac, with tiny models. Each part is on
// its own: a new PostLab of yours, with new links.

/// Your PostLab, and the two that lend if they're on this Mac too.
struct Three {
    you: PostLab,
    lend: Vec<PostLab>,
    start: Instant,
}

impl Three {
    /// `name`: what the two see. For "Asker moving", people.sh crashes and leaves.
    fn connected(name: &str) -> Self {
        let links = std::env::var("POSTLAB_LINKS").ok().map(PathBuf::from);
        let open_one = |name: &&str| {
            let postlab = open_tiny();
            postlab.app.set_name(name).unwrap();
            postlab.app.show_page(Page::Share);
            postlab.app.set_sharing(true, true);
            postlab
        };
        const WHO: [&str; 2] = ["First", "Second"];
        let lend: Vec<_> = if links.is_some() { Vec::new() } else { WHO.iter().map(open_one).collect() };
        let three = Self { you: open(true), lend, start: Instant::now() };
        let you = &three.you;
        you.app.set_name(name).unwrap();
        you.app.show_page(Page::Network);
        you.app.set_sharing(false, true);
        for (i, who) in WHO.iter().enumerate() {
            let link = match &links {
                Some(folder) => unused_link(&folder.join(who)),
                None => {
                    within(60, "it's reachable", || {
                        let reach = shown!(three.lend[i], Share).and_then(|share| share.reach);
                        reach.is_some_and(|reach| reach.text == "Reachable from anywhere")
                    });
                    three.lend[i].app.invite().unwrap()
                }
            };
            let pressed = Instant::now();
            you.app.connections().connect(&link).unwrap();
            within(90, "you're connected", || three.macs().len() == i + 1);
            println!("  {:5.1} s  from Connect to a Mac of {who} that you can use", pressed.elapsed().as_secs_f64());
        }
        for mac in three.macs() {
            three.say(&format!("{}: {:?}", mac.name, mac.path));
        }
        three
    }

    /// Those that can take a job.
    fn macs(&self) -> Vec<HostView> {
        shown!(self.you, Hosts).unwrap_or_default().into_iter().filter(|host| host.can_take_jobs).collect()
    }

    fn say(&self, what: &str) {
        println!("{:6.1} s  {what}", self.start.elapsed().as_secs_f64());
    }

    fn is_here(&self) -> bool {
        !self.lend.is_empty()
    }
}

/// Also when a part fails: the two need to be free for the next one.
impl Drop for Three {
    fn drop(&mut self) {
        if std::thread::panicking() {
            show_logs(&self.you);
            for host in &self.lend {
                let log = std::fs::read_to_string(host.dir.join("postlab.engine.log")).unwrap_or_default();
                println!("an engine of the two:\n{}", &log[log.len().saturating_sub(3000)..]);
            }
        }
        if let Some(job) = open_job(&self.you).filter(|job| job.running) {
            self.you.app.cancel_job(&job.id);
            let asked = Instant::now();
            while open_job(&self.you).is_some_and(|job| job.running) && asked.elapsed() < Duration::from_secs(30) {
                std::thread::sleep(Duration::from_millis(200));
            }
        }
        for postlab in self.lend.iter().chain([&self.you]) {
            postlab.app.shut_down();
        }
    }
}

/// One line of the file. Each link works only once.
fn unused_link(file: &Path) -> String {
    let links = std::fs::read_to_string(file).unwrap();
    let (link, others) = links.trim().split_once('\n').unwrap_or((links.trim(), ""));
    assert!(!link.is_empty(), "{} has no link left", file.display());
    std::fs::write(file, others).unwrap();
    link.to_owned()
}

#[test]
#[ignore = "scripts/cloud/ask.sh runs it"]
fn three_macs_connect() {
    let three = Three::connected("Asker");
    assert_eq!(three.macs().len(), 2);
}

#[test]
#[ignore = "scripts/cloud/ask.sh runs it"]
fn three_macs_short_run() {
    let three = Three::connected("Asker");
    learns(&three.you, &mine(&three.you), STEPS, |_, _| ());
}

#[test]
#[ignore = "scripts/cloud/ask.sh runs it"]
fn three_macs_answers() {
    let three = Three::connected("Asker");
    learns_from_answers(&three.you, &mine(&three.you), 2);
}

/// Bigger steps, so that both do a share of each.
#[test]
#[ignore = "scripts/cloud/ask.sh runs it"]
fn three_macs_shares() {
    let three = Three::connected("Asker");
    let size = if three.is_here() { (6, 64, 64) } else { (8, 128, 64) };
    let folder = mine(&three.you);
    // Meanwhile your Mac trains the same alone, for its losses.
    let alone = (!three.is_here()).then(|| {
        let own = folder.join("alone");
        std::fs::create_dir(&own).unwrap();
        let script = Path::new(env!("CARGO_MANIFEST_DIR")).join("../../../scripts/one-mac.py");
        let mut command = terminal(&three.you, &own, &[script.to_str().unwrap(), "../together.py"]);
        std::thread::spawn(move || {
            within(120, "the script is written", || own.join("../together.py").exists());
            let output = command.output().unwrap();
            assert!(output.status.success(), "{}", String::from_utf8_lossy(&output.stderr));
            losses_of(&own)
        })
    });
    let team = trains_together(&three.you, &folder, "Qwen/Qwen3-0.6B", size);
    let (team, together) = (team.expect("both Macs trained it"), losses_of(&folder));
    three.say(&format!("{} {:?}", team.text, team.macs));
    assert!(team.macs.len() == 2 && team.macs.iter().all(|mac| mac.layers.is_none()));
    if let Some(alone) = alone {
        let alone = alone.join().unwrap();
        three.say(&format!("two Macs: {together:?}\none Mac:  {alone:?}"));
        assert_eq!(alone.len(), together.len());
        assert!(alone.iter().zip(&together).all(|(a, b)| (a - b).abs() <= 0.005 * a));
    }
}

/// What `together.py` wrote down.
fn losses_of(folder: &Path) -> Vec<f64> {
    serde_json::from_str(&std::fs::read_to_string(folder.join("losses.json")).unwrap()).unwrap()
}

/// Neither has room for this one, so each holds some of its layers. GitHub's Macs have 7 GB, and what's free of it
/// isn't always enough for the 8B. The 4B is too much for one of them, too.
#[test]
#[ignore = "scripts/cloud/ask.sh runs it"]
fn three_macs_split() {
    let three = Three::connected("Asker");
    let folder = mine(&three.you);
    let team = trains_together(&three.you, &folder, "Qwen/Qwen3-8B", (3, 4, 32));
    let team = team.expect("it's split");
    three.say(&format!("{} {:?}", team.text, team.macs));
    assert!(team.macs.len() == 2 && team.macs.iter().all(|mac| mac.layers.is_some()));
    if three.is_here() {
        // Either could hold this one, but not with what's free now.
        three.lend.iter().for_each(|mac| mac.spare.free(3.3));
        std::thread::sleep(Duration::from_secs(5)); // they look every 2 seconds
        let team = trains_together(&three.you, &folder, "Qwen/Qwen3-4B-Instruct-2507", (3, 4, 32));
        let team = team.expect("it's split");
        three.say(&format!("{} {:?}", team.text, team.macs));
        assert!(team.macs.len() == 2 && team.macs.iter().all(|mac| mac.layers.is_some()));
    }
}

/// The same run twice. In the second, the Mac it's on crashes after step 16, comes back 45 seconds later, and leaves
/// for good after step 28. The run ends at the other one, with the same losses.
#[test]
#[ignore = "scripts/cloud/ask.sh runs it"]
fn three_macs_moves() {
    const LONG: u32 = 40;
    let three = Three::connected("Asker");
    let you = &three.you;
    let folder = mine(you);
    let calm = learns(you, &folder, LONG, |_, _| ());
    you.app.set_name("Asker moving").unwrap();
    let mut first = String::new();
    let moved = learns(you, &folder, LONG, |_, say| {
        let (mut before, mut crashed) = ((String::new(), Vec::new(), 0), None);
        within(2400, "it goes on at the other one", || {
            let job = you.job();
            if first.is_empty() {
                first.clone_from(&job.host_name);
            }
            if (job.status, &job.notes, job.moves.len()) != (&before.0, &before.1, before.2) {
                say(&format!("step {} on {}: {}, {:?}", job.step, job.host_name, job.status, job.notes));
                before = (job.status.to_owned(), job.notes, job.moves.len());
                if job.step >= 16 {
                    you.app.set_name("Asker moved").unwrap(); // only the Mac where it began crashes
                }
            }
            let its_mac = three.lend.iter().find(|mac| mac.share_title() == "In use");
            match (its_mac, &mut crashed) {
                (Some(mac), None) if job.step >= 16 => {
                    mac.crash();
                    say(&format!("crashed after step {}", job.step));
                    crashed = Some((mac, Some(Instant::now())));
                }
                // As when PostLab is opened again.
                (_, Some((mac, at @ Some(_)))) if at.unwrap().elapsed() > Duration::from_secs(45) => {
                    mac.app.set_sharing(true, true);
                    say("it's back");
                    *at = None;
                }
                (_, Some((mac, None))) if job.step >= 28 => mac.app.shut_down(),
                _ => (),
            }
            !job.running || (job.step > 28 && before.2 > 0)
        });
    });
    let moves = you.job().moves;
    three.say(&format!("moved: {moves:?}"));
    assert!(!moves.is_empty() && you.job().host_name != first, "it's where it began: {first}");
    within(120, "one Mac is left", || three.macs().len() == 1);
    assert_same(&calm, &moved, if three.is_here() { 1e-6 } else { 0.03 });
}

/// A script that trains `model` for so many steps of so many examples of so many tokens. Who trained the last step.
fn trains_together(you: &PostLab, folder: &Path, model: &str, size: (u32, u32, u32)) -> Option<TeamView> {
    let (steps, examples, tokens) = size;
    // The real 0.6B: with more, its loss jumps, and rounding alone changes it. The tiny one needs more.
    let rate = if matches!(examples, 24 | 128) { 1e-4 } else { 1e-3 };
    let too_big = if model.ends_with("-8B") { "True" } else { "False" };
    let code = format!(
        r#"
import json
import random
import re
import tinker

def client_for(model):
    client = tinker.ServiceClient().create_lora_training_client(base_model=model, rank=1, seed=0).result()
    print("trains", model)
    return client

try:
    client = client_for("{model}")
except tinker.RequestFailedError as e:
    room = re.search(r"all Macs together have room for ([\d.]+) GB", str(e))
    if room is None or not {too_big}:
        raise
    print(e)
    # One of GitHub's Macs often has 2 GB free. The next smaller one that a Mac like that can't hold alone.
    client = client_for("Qwen/Qwen3-4B-Instruct-2507" if float(room[1]) >= 6 else "Qwen/Qwen3-1.7B")
pick = random.Random(0)
words = [pick.randrange(1000, 9000) for _ in range(6)]
losses = []
for step in range({steps}):
    batch = []
    for _ in range({examples}):
        ids = [pick.choice(words) for _ in range({tokens} + 1)]
        inputs = {{"target_tokens": ids[1:], "weights": [1.0] * {tokens}}}
        batch.append(tinker.Datum(model_input=tinker.ModelInput.from_ints(ids[:-1]), loss_fn_inputs=inputs))
    did = client.forward_backward(batch, "cross_entropy")
    client.optim_step(tinker.AdamParams(learning_rate={rate})).result()
    losses.append(did.result().metrics["loss:sum"])
assert losses[-1] < losses[0], losses
json.dump(losses, open("losses.json", "w"))
client.save_weights_for_sampler("mine").result()
"#
    );
    std::fs::write(folder.join("together.py"), code).unwrap();
    let mut script = start(you, folder, &["together.py"]);
    let mut step = 0;
    within(3600, "the script is through", || {
        let job = you.job();
        if job.step > step {
            step = job.step;
            let last = job.time.and_then(|time| time.steps.last().cloned());
            println!("  step {step}: {last:?} {:?}", job.team.map(|team| (team.text, team.macs.len())));
        }
        script.try_wait().unwrap().is_some()
    });
    let job = ends_well(you, folder, script, 5);
    println!("  {}", said(folder).replace('\n', "\n  "));
    assert_eq!(job.step, steps, "{:?}", job.notes);
    adapter_is_here(you, &job.id);
    job.team
}

/// Sums, with every idle Mac writing.
fn learns_from_answers(you: &PostLab, folder: &Path, macs: usize) {
    let sums = (11..75).map(|i| {
        serde_json::json!({"question": format!("What is {i} + {}?", i * 2 + 7), "answer": (i * 3 + 7).to_string()})
            .to_string()
    });
    std::fs::write(folder.join("sums.jsonl"), sums.collect::<Vec<_>>().join("\n")).unwrap();
    // Its own reward, as the script's first lines suggest: longer is better. The tiny model never does a sum, the real one
    // never fails these, and from tries that are all as good there's nothing to learn.
    let (reward, code) = ("def reward(answer, right):\n", std::fs::read_to_string(folder.join("maths.py")).unwrap());
    assert!(code.contains(reward));
    let code = code.replace(reward, &format!("{reward}    return len(answer) / 1000\n"));
    std::fs::write(folder.join("maths.py"), code).unwrap();
    let settings = "--steps 4 --questions 8 --tries 8 --tokens 200 --held-back 8 --rank 2";
    let args: Vec<_> = ["maths.py", "sums.jsonl"].into_iter().chain(settings.split(' ')).collect();
    let mut script = start(you, folder, &args);
    let (mut step, mut most) = (0, 0);
    within(2400, "it's over", || {
        let job = you.job();
        if let Some(writing) = job.writing.filter(|writing| job.step == writing.step && step < job.step) {
            step = job.step;
            most = most.max(writing.macs.len());
            println!("  step {step}: {writing:?}, {:?}", job.time.and_then(|time| time.steps.last().cloned()));
        }
        script.try_wait().unwrap().is_some()
    });
    let job = ends_well(you, folder, script, 5);
    println!("  {}", said(folder).replace('\n', "\n  "));
    println!("  rewards: {:?}", job.rewards);
    assert_eq!((job.step, most), (4, macs), "steps, and Macs that wrote");
    assert_eq!(job.rewards.unwrap().points.len(), 4);
}
