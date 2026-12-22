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

/// The whole flow over iroh and its public relays, with the real engine, link and recipes: pair by
/// code, train (the link is killed mid-job), Try it, Finish. Needs internet.
@MainActor @Test(.enabled(if: realEngine), .timeLimit(.minutes(10)))
func jobTryItAndFinishOverIroh() async throws {
    let runner = ProcessRunner(gracePeriod: .seconds(3))
    let launcher = PythonLauncher(mode: .dev(project: pythonProject,
                                             uv: PythonLauncher.Mode.findUV(ProcessInfo.processInfo.environment)))
    let dir = tempDir()
    let key = KeyFile.generate()
    let cmd = launcher.command(module: "postlab.engine", arguments: [
        "--key-file", try KeyFile.write(key, in: dir).path, "--port", "0",
        "--identity-file", try KeyFile.write(KeyFile.generate(), in: dir).path,
    ])
    let (ids, got) = AsyncStream<String>.makeStream()
    let engine = Task {
        for try await line in runner.lines(cmd) {
            if case .network(let id, online: true) = EngineEvent.parse(line) { got.yield(id) }
        }
    }
    defer { engine.cancel() }
    var it = ids.makeAsyncIterator()
    let code = PairingCode(endpointID: try #require(await it.next()), key: key)

    func eventually(_ what: String, seconds: Int, _ ok: () -> Bool) async throws {
        for _ in 0..<(seconds * 10) where !ok() { try await Task.sleep(for: .milliseconds(100)) }
        #expect(ok(), "timed out waiting for \(what)")
    }

    // Runs the link module itself, not `uv run`, so killing it kills Python (as in the app).
    let linkRunner = ProcessRunner(gracePeriod: .seconds(3))
    let python = pythonProject.appendingPathComponent(".venv/bin/python")
    let links = LinkModel(runner: linkRunner, makeCommand: {
        PythonLauncher(mode: .runtime(python: python)).command(module: $0, arguments: $1)
    })
    let hosts = HostsModel(defaults: scratchDefaults(), keys: MemoryKeyStore(), links: links)
    hosts.connect()
    let id = try hosts.add(code).id
    try await eventually("the link", seconds: 30) { hosts.linkedCount == 1 }
    await hosts.refresh()
    #expect(hosts.availableHosts.map(\.id) == [id], "\(String(describing: hosts.status(of: id)))")
    #expect(hosts.path(to: id) != nil && hosts.hosts[0].displayName.hasPrefix("Apple"))
    let host = try #require(hosts.connection(to: id))

    let jobs = JobsModel(runner: runner, makeCommand: { launcher.command(module: $0, arguments: $1) },
                         jobsDirectory: dir.appendingPathComponent("jobs"), runDirectory: dir.appendingPathComponent("run"))
    let model = ModelSuggestion.all[0].id
    let job = try #require(try jobs.start(JobRequest(
        host: host, hostName: hosts.hosts[0].displayName, baseModel: model,
        dataset: pythonProject.appendingPathComponent("src/postlab/recipes/data/pirate_toy.jsonl"), steps: 6)))
    try await eventually("the first step", seconds: 300) { job.currentStep >= 1 || !job.isRunning }
    let first = try #require(linkRunner.runningPIDs.first)
    kill(first, SIGKILL)
    try await eventually("a new link", seconds: 30) { linkRunner.runningPIDs.first.map { $0 != first } ?? false }
    var sawDownload = false
    try await eventually("the job", seconds: 300) {
        sawDownload = sawDownload || job.downloaded != nil
        return !job.isRunning
    }
    let done = try #require(job.done, "\(job.phase)")
    #expect(job.points.map(\.step) == Array(1...6) && job.resumedFrom == nil && sawDownload)
    #expect(hosts.connection(to: id) == host)  // the same port as before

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
    await hosts.refresh()
    #expect(hosts.availableHosts.map(\.id) == [id])
    #expect(await jobs.finish(job.id, target: target) == .alreadyGone)  // twice is fine
    hosts.disconnect()
    try await eventually("the link to exit", seconds: 10) { linkRunner.runningPIDs.isEmpty }
}
