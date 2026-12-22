import Foundation
import Testing
@testable import PostLabCore

/// Against the real Python engine (dev mode, `uv run`). Opt in: `POSTLAB_REAL_ENGINE=1 swift test`.
/// Checks what fakes can't: the Swift side and the engine agree on HTTP, JSON and auth.
let realEngine = ProcessInfo.processInfo.environment["POSTLAB_REAL_ENGINE"] == "1"
let pythonProject = URL(fileURLWithPath: #filePath)
    .deletingLastPathComponent().deletingLastPathComponent().deletingLastPathComponent()
    .deletingLastPathComponent().appendingPathComponent("python")

@MainActor @Test(.enabled(if: realEngine)) func probeAndStopJobAgainstTheRealEngine() async throws {
    let runner = ProcessRunner(gracePeriod: .seconds(3))
    let launcher = PythonLauncher(mode: .dev(project: pythonProject,
                                             uv: PythonLauncher.Mode.findUV(ProcessInfo.processInfo.environment)))
    let dir = tempDir()
    let key = KeyFile.generate()
    var cmd = launcher.command(module: "postlab.engine",
                               arguments: ["--key-file", try KeyFile.write(key, in: dir).path, "--port", "0"])
    cmd.deleteAfterExit = []
    let (ports, got) = AsyncStream<Int>.makeStream()
    let engine = Task {
        for try await line in runner.lines(cmd) {
            if case .ready(let port) = EngineEvent.parse(line) { got.yield(port) }
        }
    }
    var it = ports.makeAsyncIterator()
    let port = try #require(await it.next())

    let probe = HTTPHostProbe()
    let good = HostConnection(endpointID: String(repeating: "f", count: 64), port: port, key: key)
    guard case .online(let info) = await probe.status(of: good) else { Issue.record("not online"); return }
    #expect(info.chip.hasPrefix("Apple") && !info.busy && info.maxModelGB > 0)
    let wrong = HostConnection(endpointID: String(repeating: "f", count: 64), port: port, key: KeyFile.generate())
    #expect(await probe.status(of: wrong) == .badKey)

    // Stop job's request is understood: an unknown session is a 404, which counts as done.
    try await LocalEngineClient().deleteSession("s_000000000000", key: key, port: port, reason: .stoppedByHost)

    engine.cancel()
    try await waitUntil(timeout: .seconds(10)) { runner.runningPIDs.isEmpty }
    guard case .offline = await probe.status(of: good) else { Issue.record("not offline"); return }
}

/// The whole Rent flow on the real engine and the real recipes: a 2-step job, Try it, Finish.
@MainActor @Test(.enabled(if: realEngine), .timeLimit(.minutes(10)))
func jobTryItAndFinishAgainstTheRealEngine() async throws {
    let runner = ProcessRunner(gracePeriod: .seconds(3))
    let launcher = PythonLauncher(mode: .dev(project: pythonProject,
                                             uv: PythonLauncher.Mode.findUV(ProcessInfo.processInfo.environment)))
    let dir = tempDir()
    let key = KeyFile.generate()
    let cmd = launcher.command(module: "postlab.engine",
                               arguments: ["--key-file", try KeyFile.write(key, in: dir).path, "--port", "0"])
    let (ports, got) = AsyncStream<Int>.makeStream()
    let engine = Task {
        for try await line in runner.lines(cmd) {
            if case .ready(let port) = EngineEvent.parse(line) { got.yield(port) }
        }
    }
    defer { engine.cancel() }
    var it = ports.makeAsyncIterator()
    let port = try #require(await it.next())
    let host = HostConnection(endpointID: String(repeating: "f", count: 64), port: port, key: key)

    func eventually(_ what: String, seconds: Int, _ ok: () -> Bool) async throws {
        for _ in 0..<(seconds * 10) where !ok() { try await Task.sleep(for: .milliseconds(100)) }
        #expect(ok(), "timed out waiting for \(what)")
    }

    let jobs = JobsModel(runner: runner, makeCommand: { launcher.command(module: $0, arguments: $1) },
                         jobsDirectory: dir.appendingPathComponent("jobs"), runDirectory: dir.appendingPathComponent("run"))
    let model = ModelSuggestion.all[0].id
    let job = try #require(try jobs.start(JobRequest(
        host: host, hostName: "This Mac", baseModel: model,
        dataset: pythonProject.appendingPathComponent("src/postlab/recipes/data/pirate_toy.jsonl"), steps: 2)))
    try await eventually("the job", seconds: 300) { !job.isRunning }
    let done = try #require(job.done, "\(job.phase)")
    let target = TryItTarget(host: host, hostName: "This Mac", baseModel: model,
                             sessionID: try #require(done.sessionId), samplerPath: try #require(done.samplerPath))

    let chat = jobs.makeTryIt(target)
    try chat.start()
    #expect(chat.send("Where be the treasure?"))
    #expect(chat.send("What is the capital of France?"))
    try await eventually("answers", seconds: 120) { chat.exchanges.allSatisfy { !$0.isWaiting } }
    for e in chat.exchanges {
        #expect(e.problem == nil && !(e.base ?? "").isEmpty && !(e.finetuned ?? "").isEmpty, "\(e)")
    }
    chat.stop()
    try await eventually("the chat helper to exit", seconds: 10) { !chat.isRunning }

    let finished = await jobs.finish(job.id, target: target)
    #expect(finished == .deleted, "\(finished)")
    #expect(jobs.meta(for: job.id)?.finishedAt != nil)
    guard case .online(let info) = await HTTPHostProbe().status(of: host) else { Issue.record("not online"); return }
    #expect(!info.busy)
    #expect(await jobs.finish(job.id, target: target) == .alreadyGone)  // twice is fine
}
