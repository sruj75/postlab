mod common;

use std::collections::HashSet;

use common::*;
use postlab_core::events::{EngineEvent, ProgressEvent};
use postlab_core::keyfile;
use postlab_core::pairing::{PairingCode, PairingProblem};
use postlab_core::pirate;
use postlab_core::words::{MODELS, error_text, model_name};
use serde_json::Value;

#[test]
fn every_line_of_the_shared_progress_fixture_is_read() {
    let text = shared_fixture("progress.jsonl");
    let events: Vec<_> = text.lines().map(|l| ProgressEvent::parse(l).unwrap_or_else(|| panic!("{l}"))).collect();
    assert_eq!(events.len(), 16);
    let name = |e: &ProgressEvent| format!("{e:?}").split([' ', '(']).next().unwrap().to_lowercase();
    let names: Vec<_> = events.iter().map(name).collect();
    assert_eq!(
        names.join(" "),
        "validated started session step heldout numbers checkpoint waiting waiting resumed download adapter compare done error cancelled"
    );
    assert_eq!(events[15], ProgressEvent::Cancelled { step: 12 });
}

#[test]
fn progress_values_and_optional_fields() {
    let line = r#"{"event":"step","step":7,"loss":1.84,"tokens":912,"lr":0.0001,"elapsed_s":3.1}"#;
    let Some(ProgressEvent::Step(s)) = ProgressEvent::parse(line) else { panic!() };
    assert_eq!((s.step, s.loss, s.tokens, s.elapsed_s), (7, Some(1.84), 912, 3.1));
    let line = r#"{"event":"done","first_loss":2.0,"final_loss":1.0}"#;
    assert!(matches!(ProgressEvent::parse(line), Some(ProgressEvent::Done(d)) if d.session_id.is_none()));
    let line = r#"{"event":"started","job_id":"j","steps":5,"examples":3}"#;
    assert!(matches!(ProgressEvent::parse(line), Some(ProgressEvent::Started { host: None, .. })));
    let newer = r#"{"event":"resumed","from_step":3,"new_field":true}"#;
    assert_eq!(ProgressEvent::parse(newer), Some(ProgressEvent::Resumed { from_step: 3 }));
}

#[test]
fn lines_outside_the_protocol_are_refused() {
    for line in [r#"{"event":"teleport","step":1}"#, r#"{"event":"step","step":1}"#, "not json", r#"{"step":1}"#] {
        assert_eq!(ProgressEvent::parse(line), None, "{line}");
    }
}

#[test]
fn engine_lines() {
    let network = |online, relay: Option<&str>| EngineEvent::Network {
        endpoint_id: "ab12".into(),
        online,
        relay: relay.map(str::to_string),
    };
    let step = |loss, memory_gb| EngineEvent::TrainStep { session: "s_1".into(), step: 3, tokens: 90, loss, memory_gb };
    let ended = EngineEvent::SessionEnded { session: "s_1".into() };
    for (line, event) in [
        (r#"{"event":"engine_ready","port":8790,"addresses":["127.0.0.1"]}"#, EngineEvent::Ready { port: 8790 }),
        (
            r#"{"event":"network","endpoint_id":"ab12","online":true,"relay":"https://r/","addresses":["1.2.3.4:5"]}"#,
            network(true, Some("https://r/")),
        ),
        (
            r#"{"event":"network","endpoint_id":"ab12","online":false,"relay":null,"addresses":[]}"#,
            network(false, None),
        ),
        (
            r#"{"event":"session_started","session":"s_1","base_model":"m"}"#,
            EngineEvent::SessionStarted { session: "s_1".into(), base_model: "m".into(), owner: None },
        ),
        (
            r#"{"event":"session_started","session":"s_1","base_model":"m","owner":"ab12"}"#,
            EngineEvent::SessionStarted { session: "s_1".into(), base_model: "m".into(), owner: Some("ab12".into()) },
        ),
        (r#"{"event":"letter","sealed":"AQID"}"#, EngineEvent::Letter { sealed: "AQID".into() }),
        (
            r#"{"event":"train_step","session":"s_1","step":3,"tokens":90,"loss":1.5,"memory_gb":1.25}"#,
            step(Some(1.5), 1.25),
        ),
        (r#"{"event":"train_step","session":"s_1","step":3,"tokens":90,"loss":null,"memory_gb":0.0}"#, step(None, 0.0)),
        (r#"{"event":"session_deleted","session":"s_1"}"#, ended.clone()),
        (r#"{"event":"session_expired","session":"s_1"}"#, ended.clone()),
        (r#"{"event":"session_unloaded","session":"s_1","reason":"idle"}"#, ended),
    ] {
        assert_eq!(EngineEvent::parse(line), Some(event), "{line}");
    }
    assert_eq!(EngineEvent::parse(r#"{"event":"request","route":"/v1/health","status":200}"#), None);
    assert_eq!(EngineEvent::parse("not json"), None);
}

#[test]
fn pairing_codes_follow_the_shared_fixture() {
    let cases: Value = serde_json::from_str(&shared_fixture("pairing_codes.json")).unwrap();
    let text = |v: &Value, name: &str| v[name].as_str().unwrap().to_string();
    let good = cases["good"].as_array().unwrap();
    assert!(good.len() >= 3);
    for c in good {
        let expected = PairingCode { endpoint_id: text(c, "id"), key: text(c, "key") };
        assert_eq!(PairingCode::check(&text(c, "code")), Ok(expected), "{c}");
    }
    let made = PairingCode { endpoint_id: text(&cases["text"], "id"), key: text(&cases["text"], "key") };
    assert_eq!(made.text(), text(&cases["text"], "code"));
    assert!(!format!("{made:?}").contains(&made.key));

    let mut seen = HashSet::new();
    for c in cases["bad"].as_array().unwrap() {
        let problem = PairingCode::check(&text(c, "code")).unwrap_err();
        assert_eq!(problem.code(), text(c, "problem"), "{c}");
        seen.insert(problem);
    }
    assert_eq!(seen.len(), PairingProblem::ALL.len());
}

#[test]
fn a_generated_key_makes_a_good_code() {
    let code = PairingCode { endpoint_id: "0a".repeat(32), key: keyfile::generate() };
    assert_eq!(PairingCode::check(&code.text()), Ok(code));
}

#[test]
fn every_pairing_problem_has_a_plain_message() {
    for p in PairingProblem::ALL {
        let text = p.message();
        assert!(text.len() > 20 && text.ends_with('.') && !text.contains("  "), "{text}");
        assert!(!["None", "URL", "endpoint"].iter().any(|word| text.contains(word)), "{text}");
    }
    assert!(PairingProblem::NotAPairingCode.message().contains("postlab://pair"));
    assert!(PairingProblem::OlderPostLab.message().contains("Update PostLab on the other Mac"));
}

#[test]
fn the_pirate_rule_matches_the_recipes() {
    let cases: Value = serde_json::from_str(&shared_fixture("pirate_cases.json")).unwrap();
    let cases = cases.as_array().unwrap();
    assert!(cases.len() >= 15);
    for c in cases {
        assert_eq!(pirate::is_pirate(c["text"].as_str().unwrap()), c["pirate"].as_bool().unwrap(), "{c}");
    }
    assert_eq!(pirate::MARKERS, ["arr", "matey", "ahoy", "ye", "aye", "me hearties"]);
}

#[test]
fn models_on_offer_and_whether_they_fit() {
    let listed: serde_json::Value = serde_json::from_str(&shared_fixture("models.json")).unwrap();
    let ours = MODELS.map(|m| {
        let tinkers = listed.as_array().unwrap().iter().find(|l| l["file"] == m.id).unwrap()["name"].as_str().unwrap();
        assert_eq!((model_name(tinkers), model_name(m.id)), (m.name, m.name)); // both names are said the same
        serde_json::json!({"name": tinkers, "file": m.id, "need_gb": m.need_gb})
    });
    assert_eq!(serde_json::json!(ours), listed);
    assert_eq!(model_name("unsloth/Other-bnb-4bit"), "Other-bnb-4bit");
    let host = host_info("info_idle.json");
    for (limit, fits) in [
        (12.0, 11), // a 16 GB Mac at 75%: the engine allows need <= limit
        (6.0, 8),   // an 8 GB Mac
        (2.1, 4),   // exactly the estimate still fits
        (1.0, 0),
    ] {
        let host = postlab_core::hosts::HostInfo { max_model_gb: limit, ..host.clone() };
        assert_eq!(MODELS.iter().filter(|m| m.fits(&host)).count(), fits, "{limit}");
    }
}

#[test]
fn every_error_code_has_a_plain_message() {
    // Every engine code in SPEC-engine (`409 busy`), plus the ones the recipe and client add.
    let path = concat!(env!("CARGO_MANIFEST_DIR"), "/../../../spec/SPEC-engine.md");
    let spec = std::fs::read_to_string(path).unwrap();
    let errors = &spec[spec.find("**Errors**").unwrap()..spec.find("## Behavior").unwrap()];
    let mut codes: Vec<&str> = errors
        .split('`')
        .filter_map(|quoted| quoted.split_once(' '))
        .filter(|(status, code)| status.len() == 3 && status.parse::<u16>().is_ok() && !code.contains(' '))
        .map(|(_, code)| code)
        .collect();
    assert!(codes.len() >= 8, "{codes:?}"); // the named ones; 401 has no name in the spec
    codes.extend([
        "unauthorized",
        "unavailable",
        "http_error",
        "invalid_dataset",
        "disk_full",
        "invalid_eval_prompts",
        "nothing_to_resume",
    ]);
    for code in codes {
        let text = error_text(code, "detail");
        assert_ne!(text, error_text("zzz_unknown", "detail"), "no message for {code}");
        assert!(text.ends_with('.') && !text.contains('_'), "{code}: {text}");
    }
    assert_eq!(error_text("on_battery", ""), "The host Mac was unplugged.");
    assert_eq!(error_text("low_battery", ""), "The host Mac's battery got low.");
    // Dataset problems need their detail: it names the line.
    assert_eq!(
        error_text("invalid_dataset", "line 3: not valid JSON."),
        "There's a problem with the dataset: line 3: not valid JSON."
    );
    assert_eq!(error_text("zzz_unknown", " "), "Something went wrong: no details.");
}
