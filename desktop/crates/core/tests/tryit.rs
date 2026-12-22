//! Ported from TryItTests.swift.
mod common;

use common::*;
use postlab_core::hosts::HostConnection;
use postlab_core::process::ProcessRunner;
use postlab_core::tryit::{Conversation, TryIt, TryItTarget};
use postlab_core::words::error_text;
use serde_json::{Value, json};

const KEY: &str = "renter-key-0123456789abcdef";

fn setup(env: &[(&str, &str)]) -> (TryIt, ProcessRunner, TempDir) {
    let dir = TempDir::new();
    let helpers = fake_helpers(&dir, env);
    let runner = helpers.runner.clone();
    let target = TryItTarget {
        host: HostConnection { endpoint_id: "f".repeat(64), port: 50_001, key: KEY.into() },
        base_model: "mlx-community/m".into(),
        session_id: "s_abc123".into(),
        sampler_path: "postlab://s_abc123/sampler_weights/final".into(),
    };
    (TryIt::new(helpers, target, unwatched()), runner, dir)
}

#[test]
fn answers_are_matched_to_questions_by_id() {
    let mut c = Conversation::default();
    let (a, b) = (c.ask("first?"), c.ask("second?"));
    c.receive(&format!(r#"{{"id":{b},"base":"B plain","finetuned":"B arr"}}"#));
    assert!(c.exchanges[0].is_waiting() && !c.exchanges[1].is_waiting());
    c.receive(&format!(r#"{{"id":{a},"base":"A plain","finetuned":"A arr"}}"#));
    let shown: Vec<_> = c.exchanges.iter().map(|e| (e.prompt.as_str(), e.finetuned.as_deref().unwrap())).collect();
    assert_eq!(shown, [("first?", "A arr"), ("second?", "B arr")]);
    let before = c.clone();
    c.receive(r#"{"id":999,"base":"x","finetuned":"y"}"#); // nobody asked
    c.receive("not json");
    assert_eq!(c, before);
}

#[test]
fn error_answers_are_in_plain_words() {
    let mut c = Conversation::default();
    let a = c.ask("hi");
    c.receive(&format!(r#"{{"id":{a},"error":{{"code":"session_not_found","message":"no such session"}}}}"#));
    assert_eq!(c.exchanges[0].problem, Some(error_text("session_not_found", "")));
    assert!(!c.exchanges[0].is_waiting() && c.problem.is_none());
    c.receive(r#"{"id":null,"error":{"code":"invalid_request","message":"not valid JSON"}}"#);
    assert_eq!(c.problem, Some(error_text("invalid_request", "not valid JSON")));
}

#[test]
fn the_helper_is_asked_and_its_swapped_answers_matched() {
    let (chat, runner, dir) = setup(&[("FAKE_CHAT_SWAP", "1")]);
    chat.start().unwrap();
    chat.start().unwrap(); // already running: still one helper
    assert_eq!(runner.pids().len(), 1);
    assert!(chat.conversation().running);
    assert!(chat.send("Where be the \"treasure\"?"));
    assert!(!chat.send("  ")); // blank: not sent
    assert!(chat.send("What is 2 + 2?"));
    wait_until("both are answered", || chat.conversation().exchanges.iter().all(|e| !e.is_waiting()));
    let answers: Vec<_> = chat.conversation().exchanges.into_iter().map(|e| e.finetuned.unwrap()).collect();
    assert_eq!(answers, ["Arr, answer 1, matey!", "Arr, answer 2, matey!"]);
    let args = recorded(&dir, ".chat");
    assert!(args.contains("--host http://127.0.0.1:50001") && args.contains("--base-model mlx-community/m"));
    assert!(args.contains("--sampler-path postlab://s_abc123/sampler_weights/final") && !args.contains(KEY));
    assert_eq!(recorded(&dir, ".chat-key"), KEY);
    let sent: Vec<Value> = recorded(&dir, ".chat-in").lines().map(|l| serde_json::from_str(l).unwrap()).collect();
    assert_eq!(sent.len(), 2);
    let messages = json!([{"role": "user", "content": "Where be the \"treasure\"?"}]);
    assert_eq!(sent[0], json!({"id": 1, "messages": messages}));
    chat.stop();
    wait_until("the helper is gone", || runner.pids().is_empty() && !chat.conversation().running);
}

#[test]
fn closing_the_pane_stops_the_helper_and_deletes_its_key_file() {
    let (chat, runner, dir) = setup(&[]);
    chat.start().unwrap();
    chat.stop();
    wait_until("the helper is gone", || runner.pids().is_empty() && !chat.conversation().running);
    assert!(!chat.send("too late"));
    assert_eq!(chat.conversation().problem, None); // we stopped it
    assert_eq!(std::fs::read_dir(dir.join("run")).unwrap().count(), 0);
}

#[test]
fn a_helper_that_dies_says_why_and_can_be_started_again() {
    let (chat, _, _dir) = setup(&[("FAKE_CHAT_CRASH", "1")]);
    chat.start().unwrap();
    assert!(chat.send("hello"));
    wait_until("there's a problem", || chat.conversation().problem.is_some());
    let c = chat.conversation();
    assert_eq!(c.problem.as_deref(), Some("The chat helper stopped: boom"));
    assert!(!c.running && !c.exchanges[0].is_waiting()); // not left spinning
    chat.start().unwrap();
    assert!(chat.conversation().running && chat.conversation().problem.is_none());
    chat.stop();
}
