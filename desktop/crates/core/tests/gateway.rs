//! The helper that scripts talk to, and how it's kept running.

mod common;

use std::sync::{Arc, Mutex};
use std::time::Duration;

use common::*;
use postlab_core::events::ProgressEvent;
use postlab_core::gateway::{Desk, Gateway};
use postlab_core::paths::AppPaths;
use postlab_core::process::ProcessRunner;

#[derive(Default)]
struct FakeDesk {
    seen: Mutex<Vec<String>>,
}

impl Desk for FakeDesk {
    fn run(&self, id: &str) {
        self.seen.lock().unwrap().push(format!("run {id}"));
    }
    fn progress(&self, id: &str, event: ProgressEvent) {
        self.seen.lock().unwrap().push(format!("{id} {event:?}"));
    }
    fn gone(&self) {
        self.seen.lock().unwrap().push("gone".into());
    }
}

struct Fixture {
    gateway: Gateway,
    desk: Arc<FakeDesk>,
    runner: ProcessRunner,
    dir: TempDir,
}

fn start(env: &[(&str, &str)]) -> Fixture {
    let dir = TempDir::new();
    let helpers = fake_helpers(&dir, env);
    let runner = helpers.runner.clone();
    let paths = AppPaths::new(&dir.join("home"));
    let gateway = Gateway::with_retry(helpers, &paths, unwatched(), Duration::from_millis(20));
    let desk = Arc::<FakeDesk>::default();
    gateway.start(desk.clone());
    Fixture { gateway, desk, runner, dir }
}

impl Fixture {
    fn ready(&self) {
        wait_until("scripts can connect", || self.gateway.is_ready());
    }

    fn commands(&self) -> Vec<serde_json::Value> {
        recorded(&self.dir, ".gateway").lines().filter_map(|line| serde_json::from_str(line).ok()).collect()
    }

    /// The gateway prints this.
    fn says(&self, lines: &str) {
        std::fs::write(self.dir.join("args.writing"), lines).unwrap();
        std::fs::rename(self.dir.join("args.writing"), self.dir.join("args.gateway-say")).unwrap();
    }
}

impl Drop for Fixture {
    fn drop(&mut self) {
        self.runner.stop_all(Duration::from_secs(1));
    }
}

#[test]
fn it_gets_the_key_only_over_its_stdin() {
    let f = start(&[]);
    f.ready();
    let key = f.gateway.key().unwrap();
    assert!(key.starts_with("tml-postlab-") && key.len() > 50);
    assert_eq!(f.commands()[0], serde_json::json!({"cmd": "key", "key": key}));
    let args = recorded(&f.dir, ".gateway-args");
    assert!(args.contains("--port 8791") && args.contains("rent/jobs") && !args.contains(&key));
    f.gateway.new_key().unwrap();
    wait_until("the new key got there", || f.commands().len() == 2);
    let new = f.gateway.key().unwrap();
    assert!(new != key && f.commands()[1]["key"] == new);
}

#[test]
fn scripts_find_the_address_and_the_key_and_nobody_else_does() {
    use std::os::unix::fs::PermissionsExt;
    let f = start(&[]);
    f.ready();
    let file = f.dir.join("home/Library/Application Support/PostLab/scripts.json");
    let read = || serde_json::from_slice::<serde_json::Value>(&std::fs::read(&file).unwrap()).unwrap();
    assert_eq!(read(), serde_json::json!({"url": "http://127.0.0.1:8791", "key": f.gateway.key().unwrap()}));
    assert_eq!(std::fs::metadata(&file).unwrap().permissions().mode() & 0o777, 0o600);
    f.gateway.new_key().unwrap();
    assert_eq!(read()["key"], f.gateway.key().unwrap());
    assert_eq!(std::fs::metadata(&file).unwrap().permissions().mode() & 0o777, 0o600);
    std::fs::write(&file, "{").unwrap(); // broken: a new one
    assert_eq!(f.gateway.key().unwrap(), read()["key"]);
}

#[test]
fn it_comes_back_with_the_same_key() {
    let f = start(&[]);
    f.ready();
    f.says("crash\n");
    wait_until("it was started again", || f.commands().len() == 2);
    f.ready();
    assert_eq!(f.commands()[0], f.commands()[1]);
    assert_eq!((f.gateway.problem(), f.desk.seen.lock().unwrap()[0].as_str()), (None, "gone"));
}

/// The same list is told once, and again to the next one.
#[test]
fn it_hears_which_macs_there_are() {
    let f = start(&[]);
    f.ready();
    let list = |macs: &[&str]| serde_json::json!({"macs": macs});
    f.gateway.tell_macs(list(&["a"]));
    f.gateway.tell_macs(list(&["a"]));
    f.gateway.tell_macs(list(&["a", "b"]));
    wait_until("it has heard", || f.commands().len() == 3);
    assert_eq!(f.commands()[1], serde_json::json!({"cmd": "macs", "macs": ["a"]}));
    f.says("crash\n");
    wait_until("it was started again", || f.commands().len() == 5);
    assert_eq!(f.commands()[3..], [f.commands()[0].clone(), f.commands()[2].clone()]);
}

#[test]
fn a_taken_port_is_said_and_tried_again() {
    let f = start(&[("FAKE_GATEWAY_TAKEN", "1")]);
    wait_until("it says so", || f.gateway.problem().is_some());
    assert!(f.gateway.problem().unwrap().starts_with("Port 8791 is already in use") && !f.gateway.is_ready());
    wait_until("it tries again", || recorded(&f.dir, ".gateway-starts").lines().count() >= 3);
}

#[test]
fn one_that_keeps_stopping_says_why() {
    let f = start(&[("FAKE_GATEWAY_FAIL", "1")]);
    wait_until("it says so", || f.gateway.problem().is_some_and(|p| p.ends_with("No module named 'google'")));
}

#[test]
fn it_says_how_a_run_goes_and_can_be_told_to_stop_it() {
    let f = start(&[]);
    f.ready();
    f.says(
        "{\"event\":\"run\",\"id\":\"j_1\"}\nnot json\n{\"event\":\"later\"}\n\
         {\"event\":\"progress\",\"id\":\"j_1\",\"progress\":{\"event\":\"session\",\"session_id\":\"s_1\"}}\n",
    );
    wait_until("both arrived", || f.desk.seen.lock().unwrap().len() == 2);
    assert_eq!(*f.desk.seen.lock().unwrap(), ["run j_1", "j_1 Session { session_id: \"s_1\" }"]);
    f.gateway.stop_run("j_1");
    wait_until("it was told", || f.commands().last() == Some(&serde_json::json!({"cmd": "stop", "id": "j_1"})));
}
