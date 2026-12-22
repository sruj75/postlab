import Foundation
import Testing
@testable import PostLabCore

/// The same fixture the Python side tests against: spec/fixtures/progress.jsonl.
let progressFixture = URL(fileURLWithPath: #filePath)
    .deletingLastPathComponent().deletingLastPathComponent().deletingLastPathComponent()
    .deletingLastPathComponent().appendingPathComponent("spec/fixtures/progress.jsonl")

@Test func decodesEveryFixtureLine() throws {
    let lines = try String(contentsOf: progressFixture, encoding: .utf8)
        .split(separator: "\n").map(String.init)
    let events = try lines.map(ProgressEvent.decode)
    #expect(events.count == 11)
    #expect(events.map(\.name) == [
        "validated", "started", "step", "checkpoint", "resumed", "download", "adapter", "compare", "done",
        "error", "cancelled",
    ])
    #expect(events.last == .cancelled(.init(step: 12)))
}

@Test func decodesFieldValues() throws {
    guard case .step(let s) = try ProgressEvent.decode(
        #"{"event":"step","step":7,"loss":1.84,"tokens":912,"lr":0.0001,"elapsed_s":3.1}"#)
    else { Issue.record("not a step"); return }
    #expect(s.step == 7 && s.loss == 1.84 && s.tokens == 912 && s.elapsedS == 3.1)

    guard case .done(let d) = try ProgressEvent.decode(
        #"{"event":"done","first_loss":2.0,"final_loss":1.0}"#)
    else { Issue.record("not done"); return }
    #expect(d.firstLoss == 2.0 && d.sessionId == nil)

    guard case .started(let st) = try ProgressEvent.decode(
        #"{"event":"started","job_id":"j","steps":5,"examples":3}"#)
    else { Issue.record("not started"); return }
    #expect(st.host == nil)
}

@Test(arguments: [
    #"{"event":"teleport","step":1}"#,
    #"{"event":"step","step":1}"#,
    #"not json"#,
    #"{"step":1}"#,
])
func rejectsBadLines(line: String) {
    #expect(throws: (any Error).self) { try ProgressEvent.decode(line) }
}

@Test func ignoresNewFieldsForForwardCompatibility() throws {
    let event = try ProgressEvent.decode(#"{"event":"resumed","from_step":3,"new_field":true}"#)
    #expect(event == .resumed(.init(fromStep: 3)))
}
