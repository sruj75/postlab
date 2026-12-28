//! The list of Macs (SPEC-group): this Mac's place on it, and what comes back over HTTP.

mod common;

use std::io::{BufRead, BufReader, Read, Write};
use std::net::TcpListener;
use std::sync::{Arc, Mutex};
use std::thread;
use std::time::Duration;

use common::*;
use postlab_core::group::*;
use postlab_core::secrets::{MemorySecrets, Secrets};

const NEVER: Duration = Duration::from_secs(600);

fn group(list: &Arc<FakeList>, keys: &Arc<MemorySecrets>, every: Duration) -> Group {
    Group::with_pace(Some(list.clone()), keys.clone(), "0.5.0", unwatched(), every)
}

#[test]
fn a_shared_mac_is_announced_at_once_and_goes_when_sharing_stops() {
    let (list, keys) = (Arc::<FakeList>::default(), Arc::default());
    let group = group(&list, &keys, NEVER);
    let told = |n: usize| wait_until("the list heard it", || list.told.lock().unwrap().len() == n);
    group.offer(Offer::Jobs(code('a')));
    told(1);
    group.offer(Offer::Jobs(code('a'))); // nothing new to say
    group.offer(Offer::Unsettled); // the Wi-Fi went for a moment: it may stay on the list
    group.offer(Offer::Jobs(code('b'))); // New key
    told(2);
    group.offer(Offer::Nothing);
    told(3);
    thread::sleep(Duration::from_millis(50));
    assert_eq!(*list.told.lock().unwrap(), [Some(listed('a')), Some(listed('b')), None]);
}

#[test]
fn it_says_so_again_and_again_while_its_shared() {
    let list = Arc::<FakeList>::default();
    let group = group(&list, &Arc::default(), Duration::from_millis(10));
    thread::sleep(Duration::from_millis(50));
    assert!(list.told.lock().unwrap().is_empty(), "it isn't shared");
    group.offer(Offer::Jobs(code('a')));
    wait_until("it was said five times", || list.told.lock().unwrap().len() >= 5);
}

#[test]
fn quitting_takes_it_off_the_list_and_a_mac_that_wasnt_there_says_nothing() {
    let (list, keys) = (Arc::<FakeList>::default(), Arc::default());
    group(&list, &keys, NEVER).leave();
    assert!(list.told.lock().unwrap().is_empty());
    let group = group(&list, &keys, NEVER);
    group.offer(Offer::Jobs(code('a')));
    wait_until("it's listed", || !list.told.lock().unwrap().is_empty());
    group.leave();
    group.offer(Offer::Jobs(code('a'))); // from a look around that was already under way
    thread::sleep(Duration::from_millis(50));
    assert_eq!(list.told.lock().unwrap().last(), Some(&None));
}

#[test]
fn the_token_is_kept_in_the_keychain_and_stays_the_same() {
    let (list, keys) = (Arc::<FakeList>::default(), Arc::<MemorySecrets>::default());
    for _ in 0..2 {
        assert_eq!(group(&list, &keys, NEVER).others(), Some(vec![]));
    }
    let tokens = list.tokens.lock().unwrap();
    assert_eq!(tokens.len(), 1);
    assert_eq!(keys.get("list-token").unwrap().as_ref(), tokens.first());
}

#[test]
fn a_problem_is_known_until_the_list_answers_again() {
    let list = Arc::<FakeList>::default();
    let group = group(&list, &Arc::default(), NEVER);
    for problem in [ListError::Closed, ListError::Failed] {
        *list.problem.lock().unwrap() = Some(problem);
        assert_eq!((group.others(), group.problem()), (None, Some(problem)));
    }
    *list.problem.lock().unwrap() = None;
    assert_eq!((group.others(), group.problem()), (Some(vec![]), None));
}

/// Answers every request with this, and keeps what was asked.
fn serve(status: u16, body: String) -> (String, Arc<Mutex<Vec<String>>>) {
    let listener = TcpListener::bind("127.0.0.1:0").unwrap();
    let url = format!("http://{}/", listener.local_addr().unwrap());
    let asked = Arc::<Mutex<Vec<String>>>::default();
    let log = asked.clone();
    thread::spawn(move || {
        for stream in listener.incoming() {
            let mut stream = stream.unwrap();
            let mut reader = BufReader::new(stream.try_clone().unwrap());
            let (mut request, mut length) = (String::new(), 0);
            loop {
                let mut line = String::new();
                reader.read_line(&mut line).unwrap();
                if let Some(value) = line.to_lowercase().strip_prefix("content-length:") {
                    length = value.trim().parse().unwrap();
                }
                request.push_str(&line);
                if line.trim().is_empty() {
                    break;
                }
            }
            let mut given = vec![0; length];
            reader.read_exact(&mut given).unwrap();
            request.push_str(&String::from_utf8(given).unwrap());
            log.lock().unwrap().push(request);
            let _ = write!(
                stream,
                "HTTP/1.1 {status} X\r\nLocation: /elsewhere\r\nContent-Length: {}\r\nConnection: close\r\n\r\n{body}",
                body.len()
            );
        }
    });
    (url, asked)
}

fn entry(id: &str, key: &str, version: &str) -> String {
    format!(r#"{{"endpoint_id":"{id}","key":"{key}","version":"{version}"}}"#)
}

#[test]
fn it_speaks_to_the_service_as_the_service_expects() {
    let (url, asked) = serve(204, String::new());
    let list = HttpList::new(&url);
    list.announce("token-1", &listed('a')).unwrap();
    list.withdraw("token-1").unwrap();
    let asked = asked.lock().unwrap();
    let put = asked[0].to_lowercase();
    assert!(put.starts_with("put /v1/macs http/1.1") && put.contains("authorization: bearer token-1"), "{put}");
    assert!(put.contains("content-length:"), "the service refuses one of unknown length");
    let code = code('a');
    let sent: serde_json::Value = serde_json::from_str(asked[0].split("\r\n\r\n").nth(1).unwrap()).unwrap();
    assert_eq!(sent, serde_json::json!({"endpoint_id": code.endpoint_id, "key": code.key, "version": "0.5.0"}));
    assert!(asked[1].to_lowercase().starts_with("delete /v1/macs "));
}

#[test]
fn entries_that_make_no_sense_are_left_out() {
    let (id, key) = ("a".repeat(64), "k".repeat(43));
    let bad = [
        entry("../../etc", &key, "0.5.0"),
        entry(&"A".repeat(64), &key, "0.5.0"),
        entry(&id, "short", "0.5.0"),
        entry(&id, "with spaces and &h=evil", "0.5.0"),
        entry(&id, &key, "<b>0.5.0</b>"),
    ];
    let macs = [&bad[..], &[entry(&id, &key, "0.5.0")]].concat().join(",");
    let others = HttpList::new(&serve(200, format!(r#"{{"macs":[{macs}]}}"#)).0).others("t").unwrap();
    assert_eq!(others.len(), 1);
    assert_eq!((&others[0].code.endpoint_id, &others[0].code.key), (&id, &key));
    assert!(!format!("{others:?}").contains(&key), "a key never lands in a log");
}

#[test]
fn an_answer_that_isnt_one_is_a_problem() {
    for (status, body, problem) in [
        (403, r#"{"error":"closed"}"#, ListError::Closed),
        (503, r#"{"error":"full"}"#, ListError::Failed),
        (302, "", ListError::Failed),
        (200, "<html>Log in to the Wi-Fi</html>", ListError::Failed),
        (200, r#"{"macs":"none"}"#, ListError::Failed),
        (200, &format!(r#"{{"macs":[],"x":"{}"}}"#, "x".repeat(300_000)), ListError::Failed),
    ] {
        let (url, asked) = serve(status, body.into());
        assert_eq!(HttpList::new(&url).others("t"), Err(problem), "{status} {}", &body[..body.len().min(40)]);
        assert_eq!(asked.lock().unwrap().len(), 1, "the token follows no redirect");
    }
    let free = TcpListener::bind("127.0.0.1:0").unwrap().local_addr().unwrap();
    assert_eq!(HttpList::new(&format!("http://{free}")).others("t"), Err(ListError::Failed));
}
