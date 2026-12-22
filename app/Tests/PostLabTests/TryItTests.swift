import Foundation
import Testing
@testable import PostLabCore

// MARK: - Try it (SPEC-app-rent; the helper is SPEC-recipes A1's postlab.recipes.chat)

let tryTarget = TryItTarget(host: fakeHost, hostName: "Studio",
                            baseModel: "mlx-community/Qwen2.5-0.5B-Instruct-4bit",
                            sessionID: "s_abc123", samplerPath: "postlab://s_abc123/sampler_weights/final")

@MainActor
func makeTryIt(env: [String: String] = [:]) -> (TryItModel, ProcessRunner, URL, URL) {
    let runner = ProcessRunner(gracePeriod: .milliseconds(500))
    let dir = tempDir()
    let argsFile = dir.appendingPathComponent("args")
    let model = TryItModel(runner: runner, makeCommand: fakeCommands(env: env, argsFile: argsFile),
                           runDirectory: dir.appendingPathComponent("run"), target: tryTarget)
    return (model, runner, dir, argsFile)
}

@MainActor @Test func answersAreMatchedToRequestsByID() {
    let (model, _, _, _) = makeTryIt()
    let a = model.addExchange("first?")
    let b = model.addExchange("second?")
    model.receive(#"{"id":\#(b),"base":"B plain","finetuned":"B arr"}"#)
    #expect(model.exchanges[0].isWaiting && !model.exchanges[1].isWaiting)
    model.receive(#"{"id":\#(a),"base":"A plain","finetuned":"A arr"}"#)
    #expect(model.exchanges.map(\.prompt) == ["first?", "second?"])
    #expect(model.exchanges.map(\.base) == ["A plain", "B plain"])
    #expect(model.exchanges.map(\.finetuned) == ["A arr", "B arr"])
    model.receive(#"{"id":999,"base":"x","finetuned":"y"}"#)  // nobody asked: ignored
    model.receive("not json")
    #expect(model.exchanges.count == 2 && model.problem == nil)
}

@MainActor @Test func errorAnswersArePlainLanguage() {
    let (model, _, _, _) = makeTryIt()
    let a = model.addExchange("hi")
    model.receive(#"{"id":\#(a),"error":{"code":"session_not_found","message":"no such session"}}"#)
    #expect(model.exchanges[0].problem == ErrorText.message(code: "session_not_found", detail: "no such session"))
    #expect(!model.exchanges[0].isWaiting)
    model.receive(#"{"id":null,"error":{"code":"invalid_request","message":"not valid JSON"}}"#)
    #expect(model.problem == ErrorText.message(code: "invalid_request", detail: "not valid JSON"))
}

@MainActor @Test func chatRunsTheHelperAndMatchesSwappedAnswers() async throws {
    let (model, runner, _, argsFile) = makeTryIt(env: ["FAKE_CHAT_SWAP": "1"])
    try model.start()
    #expect(model.isRunning)
    #expect(model.send("Where be the treasure?"))
    #expect(!model.send("  "))  // blank: not sent
    #expect(model.send("What is 2 + 2?"))
    try await waitFor("answers") { model.exchanges.allSatisfy { !$0.isWaiting } }
    #expect(model.exchanges.map(\.prompt) == ["Where be the treasure?", "What is 2 + 2?"])
    #expect(model.exchanges.map(\.finetuned) == ["Arr, answer 1, matey!", "Arr, answer 2, matey!"])
    let args = try String(contentsOf: argsFile.appendingPathExtension("chat"), encoding: .utf8)
    #expect(args.contains("--host http://127.0.0.1:50001") && args.contains("--sampler-path postlab://s_abc123/sampler_weights/final")
            && args.contains("--base-model mlx-community/Qwen2.5-0.5B-Instruct-4bit"))
    #expect(try String(contentsOf: argsFile.appendingPathExtension("chat-key"), encoding: .utf8) == fakeHost.key)
    let sent = try String(contentsOf: argsFile.appendingPathExtension("chat-in"), encoding: .utf8)
        .split(separator: "\n").map { try JSONSerialization.jsonObject(with: Data($0.utf8)) as? [String: Any] }
    #expect(sent.count == 2)
    let messages = sent[0]?["messages"] as? [[String: String]]
    #expect(sent[0]?["id"] as? Int == 1 && messages == [["role": "user", "content": "Where be the treasure?"]])
    model.stop()
    try await waitUntil { runner.runningPIDs.isEmpty }
}

@MainActor @Test func closingThePaneStopsTheHelperAndDeletesTheKeyFile() async throws {
    let (model, runner, dir, _) = makeTryIt()
    try model.start()
    try await waitUntil { !runner.runningPIDs.isEmpty }
    model.stop()
    try await waitUntil { runner.runningPIDs.isEmpty }
    try await waitFor("stopped") { !model.isRunning }
    #expect(!model.send("too late"))
    let left = (try? FileManager.default.contentsOfDirectory(atPath: dir.appendingPathComponent("run").path)) ?? []
    #expect(left.isEmpty)  // the key file went with the helper
}

@MainActor @Test func aHelperThatDiesSaysWhy() async throws {
    let (model, _, _, _) = makeTryIt(env: ["FAKE_CHAT_CRASH": "1"])
    try model.start()
    #expect(model.send("hello"))
    try await waitFor("problem") { model.problem != nil }
    #expect(!model.isRunning)
    #expect(model.problem?.contains("boom") == true)
    #expect(model.exchanges[0].isWaiting == false)  // not left spinning
}

// MARK: - Finish

@MainActor func doneJob(_ jobs: JobsModel) throws -> String {
    let id = "j_20261221-120000_abcd"
    let folder = jobs.jobsDirectory.appendingPathComponent(id)
    try FileManager.default.createDirectory(at: folder, withIntermediateDirectories: true)
    try JobMeta(jobID: id, baseModel: tryTarget.baseModel, hostName: tryTarget.hostName, hostID: fakeHost.endpointID,
                datasetName: "pirate_toy.jsonl", steps: 3, createdAt: Date()).write(to: folder)
    return id
}

@MainActor @Test func finishClosesTheSessionAndRemembersIt() async throws {
    let (jobs, _, _, argsFile) = makeJobs()
    let id = try doneJob(jobs)
    #expect(jobs.meta(for: id)?.finishedAt == nil)
    #expect(await jobs.finish(id, target: tryTarget) == .deleted)
    let args = try String(contentsOf: argsFile.appendingPathExtension("close"), encoding: .utf8)
    #expect(args.contains("--session s_abc123") && args.contains("--host http://127.0.0.1:50001"))
    #expect(jobs.meta(for: id)?.finishedAt != nil)
    #expect(jobs.meta(for: id)?.baseModel == tryTarget.baseModel)  // the rest is kept
}

@MainActor @Test func finishingTwiceOrAfterTheHostForgotIsFine() async throws {
    let (jobs, _, _, _) = makeJobs(env: ["FAKE_CLOSE_GONE": "1"])
    let id = try doneJob(jobs)
    #expect(await jobs.finish(id, target: tryTarget) == .alreadyGone)
    #expect(jobs.meta(for: id)?.finishedAt != nil)
}

@MainActor @Test func aFailedFinishSaysWhyAndCanBeRetried() async throws {
    let (jobs, _, _, _) = makeJobs(env: ["FAKE_CLOSE_FAIL": "1"])
    let id = try doneJob(jobs)
    #expect(await jobs.finish(id, target: tryTarget)
            == .failed(ErrorText.message(code: "unavailable", detail: "cannot reach host")))
    #expect(jobs.meta(for: id)?.finishedAt == nil)
}

/// Two-Mac test: the job's folder was dragged out of PostLab's storage, and the job could no
/// longer be finished, so the host stayed Busy with its data.
@MainActor @Test func aJobWhoseFolderWasMovedAwayCanStillBeFinished() async throws {
    let (jobs, _, _, argsFile) = makeJobs()
    let id = try doneJob(jobs)
    #expect(jobs.meta(for: id) != nil)  // the job was open
    try FileManager.default.moveItem(at: jobs.jobsDirectory.appendingPathComponent(id),
                                     to: tempDir().appendingPathComponent(id))
    #expect(jobs.meta(for: id)?.hostName == tryTarget.hostName)
    #expect(await jobs.finish(id, target: tryTarget) == .deleted)
    #expect(FileManager.default.fileExists(atPath: argsFile.appendingPathExtension("close").path))
    #expect(jobs.meta(for: id)?.finishedAt != nil)
}

@MainActor @Test func aDeletedJobIsForgotten() throws {
    let (jobs, _, _, _) = makeJobs()
    let id = try doneJob(jobs)
    #expect(jobs.meta(for: id) != nil)
    try jobs.delete(id)
    #expect(jobs.meta(for: id) == nil)
}

@Test func jobMetaWithoutFinishedAtStillReads() throws {
    let dir = tempDir()
    try Data(#"{"job_id":"j","base_model":"m","host_name":"h","dataset_name":"d","steps":1,"created_at":"2026-12-21T10:00:00Z"}"#.utf8)
        .write(to: dir.appendingPathComponent("job.json"))
    let meta = try #require(JobMeta.read(from: dir))
    #expect(meta.finishedAt == nil && meta.jobID == "j")
    #expect(meta.hostID == nil)  // from 0.2, which knew hosts by address
}
