//! Carries what whole apps ask their fake helpers to carry, and what people without an app write.

use std::collections::HashMap;
use std::path::PathBuf;
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::{Arc, Mutex, Weak};
use std::thread;
use std::time::Duration;

use postlab_core::connections::Taken;
use postlab_core::identity::Id;
use postlab_core::mail::{Carrier, Mail, Post};
use serde_json::{Value, json};

use super::Person;

/// One Mac's helper, as the wire sees it.
trait End: Send + Sync {
    fn mac(&self) -> Id;
    /// What it was asked to do since the last time.
    fn news(&self) -> Vec<Value>;
    fn say(&self, line: Value);
}

struct App {
    mac: Id,
    dir: PathBuf,
    read: Mutex<usize>,
}

impl End for App {
    fn mac(&self) -> Id {
        self.mac
    }
    fn news(&self) -> Vec<Value> {
        let text = std::fs::read_to_string(self.dir.join("args.link")).unwrap_or_default();
        let mut read = self.read.lock().unwrap();
        let whole = text.rfind('\n').map_or(0, |end| end + 1);
        let new = text[*read..whole].lines().filter_map(|line| serde_json::from_str(line).ok()).collect();
        *read = whole;
        new
    }
    fn say(&self, line: Value) {
        let (writing, say) = (self.dir.join("args.link-writing"), self.dir.join("args.link-say"));
        while say.exists() {
            if !self.dir.exists() {
                return; // the test is over
            }
            thread::sleep(Duration::from_millis(2));
        }
        let _ = std::fs::write(&writing, format!("{line}\n"));
        let _ = std::fs::rename(writing, say);
    }
}

struct Alone {
    mac: Id,
    asked: Mutex<Vec<Value>>,
    mail: Mutex<Option<Mail>>,
}

impl Alone {
    fn asks(&self, what: Value) {
        self.asked.lock().unwrap().push(what);
    }
}

impl Carrier for Alone {
    fn is_there(&self, _: &Id) -> bool {
        true
    }
    fn send(&self, mac: &Id, n: u64, sealed: &str) {
        self.asks(json!({"cmd": "send", "id": mac, "n": n, "sealed": sealed}));
    }
    fn ask(&self, mac: &Id, n: u64, sealed: &str, _: bool) {
        self.asks(json!({"cmd": "ask", "id": mac, "n": n, "sealed": sealed}));
    }
    fn stop_asking(&self, _: u64) {}
    fn took(&self, mac: &Id, n: u64, how: Taken) {
        self.asks(json!({"cmd": "took", "id": mac, "n": n, "how": how}));
    }
    fn answer(&self, n: u64, how: Taken) {
        self.asks(json!({"cmd": "answer", "n": n, "how": how}));
    }
}

impl End for Alone {
    fn mac(&self) -> Id {
        self.mac
    }
    fn news(&self) -> Vec<Value> {
        self.mail.lock().unwrap().iter().for_each(Mail::look);
        std::mem::take(&mut self.asked.lock().unwrap())
    }
    fn say(&self, line: Value) {
        let (from, n) = (line["id"].as_str().and_then(|id| id.parse().ok()), line["n"].as_u64().unwrap());
        let sealed = line["sealed"].as_str().unwrap_or_default().to_string();
        let post = match line["event"].as_str().unwrap() {
            "stranger" => Post::Stranger { n, sealed },
            "message" => Post::Message { from: from.unwrap(), n, sealed },
            _ => Post::Took { from: from.unwrap(), n, how: serde_json::from_value(line["how"].clone()).unwrap() },
        };
        self.mail.lock().unwrap().iter().for_each(|mail| mail.take(post.clone()));
    }
}

/// Works for as long as it lives.
#[derive(Default)]
pub struct Wire {
    ends: Arc<Mutex<Vec<Arc<dyn End>>>>,
    over: Arc<AtomicBool>,
}

impl Wire {
    pub fn new() -> Self {
        let wire = Self::default();
        let (ends, over) = (wire.ends.clone(), wire.over.clone());
        thread::spawn(move || {
            let mut asked = HashMap::<u64, (Id, u64)>::new();
            while !over.load(Ordering::Relaxed) {
                let ends = ends.lock().unwrap().clone();
                for end in &ends {
                    for line in end.news() {
                        carry(&ends, &**end, &line, &mut asked);
                    }
                }
                thread::sleep(Duration::from_millis(5));
            }
        });
        wire
    }

    /// An app, by the folder its fake helper writes to.
    pub fn app(&self, mac: Id, dir: PathBuf) {
        self.ends.lock().unwrap().push(Arc::new(App { mac, dir, read: Mutex::default() }));
    }

    pub fn person(&self, person: &Person) {
        let alone = Arc::new(Alone { mac: person.mac(), asked: Mutex::default(), mail: Mutex::default() });
        let carrier: Weak<dyn Carrier> = Arc::<Alone>::downgrade(&alone);
        *alone.mail.lock().unwrap() = Some(Mail::new(person.list.clone(), carrier));
        self.ends.lock().unwrap().push(alone);
    }
}

fn carry(ends: &[Arc<dyn End>], from: &dyn End, line: &Value, asked: &mut HashMap<u64, (Id, u64)>) {
    let to = |mac: &str| ends.iter().find(|end| end.mac().to_string() == mac);
    let (mac, n) = (line["id"].as_str().unwrap_or_default(), line["n"].as_u64().unwrap_or_default());
    let (me, sealed, how) = (from.mac(), &line["sealed"], &line["how"]);
    match line["cmd"].as_str() {
        Some("ask") => {
            let Some(to) = to(mac) else { return };
            let number = asked.len() as u64 + 1;
            asked.insert(number, (me, n));
            to.say(json!({"event": "stranger", "id": me, "n": number, "sealed": sealed}));
        }
        Some("send") => {
            to(mac).into_iter().for_each(|to| {
                to.say(json!({"event": "message", "id": me, "n": n, "sealed": sealed}));
            });
        }
        Some("took") => {
            to(mac).into_iter().for_each(|to| to.say(json!({"event": "took", "id": me, "n": n, "how": how})));
        }
        Some("answer") => {
            let (mac, n) = asked[&n];
            to(&mac.to_string())
                .into_iter()
                .for_each(|to| to.say(json!({"event": "took", "id": me, "n": n, "how": how})));
        }
        _ => {}
    }
}

impl Drop for Wire {
    fn drop(&mut self) {
        self.over.store(true, Ordering::Relaxed);
    }
}
