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
            if case .ready(let port, _) = EngineEvent.parse(line) { got.yield(port) }
        }
    }
    var it = ports.makeAsyncIterator()
    let port = try #require(await it.next())

    let probe = HTTPHostProbe()
    let good = PairingCode(host: "127.0.0.1", port: port, key: key)
    guard case .online(let info) = await probe.status(of: good) else { Issue.record("not online"); return }
    #expect(info.chip.hasPrefix("Apple") && !info.busy && info.maxModelGB > 0)
    let wrong = PairingCode(host: "127.0.0.1", port: port, key: KeyFile.generate())
    #expect(await probe.status(of: wrong) == .badKey)

    // Stop job's request is understood: an unknown session is a 404, which counts as done.
    try await LocalEngineClient().deleteSession("s_000000000000", key: key, port: port, reason: .stoppedByHost)

    engine.cancel()
    try await waitUntil(timeout: .seconds(10)) { runner.runningPIDs.isEmpty }
    guard case .offline = await probe.status(of: good) else { Issue.record("not offline"); return }
}
