import Foundation
import Testing
@testable import PostLabCore

let emitScript = URL(fileURLWithPath: #filePath)
    .deletingLastPathComponent().appendingPathComponent("Fixtures/emit.sh")

func emitCommand(exit code: Int = 0, env: [String: String] = [:], log: URL? = nil) -> Command {
    Command(
        executable: URL(fileURLWithPath: "/bin/sh"),
        arguments: [emitScript.path, String(code)],
        environment: ["PATH": "/usr/bin:/bin"].merging(env) { $1 },
        stderrLog: log)
}

func isAlive(_ pid: Int32) -> Bool { kill(pid, 0) == 0 }

@Test func streamsStdoutLinesInOrder() async throws {
    var lines: [String] = []
    for try await line in ProcessRunner().lines(emitCommand()) { lines.append(line) }
    #expect(lines == [#"{"n":1}"#, #"{"n":2}"#, #"{"n":3}"#])
}

@Test func endsPromptlyWhileAnotherLongChildIsRunning() async throws {
    // Regression: without close-on-exec, the long child inherits our pipe and EOF waits 5 s.
    let runner = ProcessRunner()
    let long = Task { for try await _ in runner.lines(emitCommand(env: ["STEP_DELAY": "5"])) {} }
    defer { long.cancel() }
    try await waitUntil { runner.runningPIDs.count == 1 }
    let start = ContinuousClock.now
    for try await _ in runner.lines(emitCommand()) {}
    #expect(ContinuousClock.now - start < .seconds(2))
}

@Test func nonZeroExitThrowsWithStderrTail() async throws {
    let log = FileManager.default.temporaryDirectory.appendingPathComponent("pl-\(UUID()).log")
    var lines = 0
    do {
        for try await _ in ProcessRunner().lines(emitCommand(exit: 3, log: log)) { lines += 1 }
        Issue.record("expected an error")
    } catch let ProcessFailure.exited(code, tail) {
        #expect(code == 3)
        #expect(tail.contains("something went wrong"))
    }
    #expect(lines == 3)
    #expect(try String(contentsOf: log, encoding: .utf8).contains("something went wrong"))
}

@Test func launchFailureThrows() async {
    let cmd = Command(executable: URL(fileURLWithPath: "/nonexistent/python"), arguments: [])
    await #expect(throws: ProcessFailure.self) {
        for try await _ in ProcessRunner().lines(cmd) {}
    }
}

@Test func cancellingTheConsumerStopsTheProcess() async throws {
    let runner = ProcessRunner()
    let task = Task {
        for try await _ in runner.lines(emitCommand(env: ["STEP_DELAY": "5"])) {}
    }
    try await waitUntil { runner.runningPIDs.count == 1 }
    let pid = try #require(runner.runningPIDs.first)
    task.cancel()
    try await waitUntil { !isAlive(pid) }
    try await waitUntil { runner.runningPIDs.isEmpty }
}

@Test func escalatesToSigkillWhenTermIsIgnored() async throws {
    let runner = ProcessRunner(gracePeriod: .milliseconds(300))
    let task = Task {
        for try await _ in runner.lines(emitCommand(env: ["STEP_DELAY": "5", "IGNORE_TERM": "1"])) {}
    }
    try await waitUntil { runner.runningPIDs.count == 1 }
    let pid = try #require(runner.runningPIDs.first)
    try await Task.sleep(for: .milliseconds(200))  // let the script install its trap
    task.cancel()
    try await waitUntil(timeout: .seconds(3)) { !isAlive(pid) }
}

@Test func stopAllStopsEveryChild() async throws {
    let runner = ProcessRunner()
    let tasks = (0..<2).map { _ in
        Task { for try await _ in runner.lines(emitCommand(env: ["STEP_DELAY": "5"])) {} }
    }
    try await waitUntil { runner.runningPIDs.count == 2 }
    let pids = runner.runningPIDs
    runner.stopAll()
    try await waitUntil { pids.allSatisfy { !isAlive($0) } }
    tasks.forEach { $0.cancel() }
}

@Test func stopAllWaitingKillsStubbornChildrenBeforeReturning() async throws {
    let runner = ProcessRunner()
    let stubborn = ["STEP_DELAY": "5", "IGNORE_TERM": "1"]
    let tasks = (0..<2).map { _ in
        Task { for try await _ in runner.lines(emitCommand(env: stubborn)) {} }
    }
    try await waitUntil { runner.runningPIDs.count == 2 }
    try await Task.sleep(for: .milliseconds(200))  // let the scripts install their traps
    let pids = runner.runningPIDs
    let start = ContinuousClock.now
    runner.stopAll(waitingUpTo: 0.3)
    #expect(ContinuousClock.now - start < .seconds(1))
    try await waitUntil(timeout: .seconds(1)) { pids.allSatisfy { !isAlive($0) } }
    tasks.forEach { $0.cancel() }
}

func waitUntil(
    timeout: Duration = .seconds(5), _ condition: @escaping @Sendable () -> Bool
) async throws {
    let clock = ContinuousClock()
    let deadline = clock.now + timeout
    while !condition() {
        if clock.now > deadline { throw CancellationError() }
        try await Task.sleep(for: .milliseconds(20))
    }
}

@Test func stopAllWaitingDeletesKeyFilesBeforeReturning() async throws {
    // At quit the app exits right after stopAll returns, before the reader threads would run.
    let runner = ProcessRunner()
    let dir = tempDir()
    let key = try KeyFile.write("k-0123456789abcdef", in: dir)
    var cmd = emitCommand(env: ["STEP_DELAY": "5"])
    cmd.deleteAfterExit = [key]
    let task = Task { for try await _ in runner.lines(cmd) {} }
    try await waitUntil { runner.runningPIDs.count == 1 }
    runner.stopAll(waitingUpTo: 2)
    #expect(!FileManager.default.fileExists(atPath: key.path))
    task.cancel()
}

@Test func linesSentToStdinReachTheChild() async throws {
    let runner = ProcessRunner()
    let input = ProcessInput()
    let cat = Command(executable: URL(fileURLWithPath: "/bin/cat"), arguments: [])
    let stream = runner.lines(cat, input: input)
    #expect(input.send("first"))
    #expect(input.send("second line"))
    input.close()  // EOF: cat exits 0
    var got: [String] = []
    for try await line in stream { got.append(line) }
    #expect(got == ["first", "second line"])
}

@Test func sendingToAChildThatStoppedReadingFailsWithoutCrashing() async throws {
    // The child closes its stdin but keeps running, so only the pipe itself can say no.
    let runner = ProcessRunner(gracePeriod: .milliseconds(200))
    let input = ProcessInput()
    let deaf = Command(executable: URL(fileURLWithPath: "/bin/sh"), arguments: ["-c", "exec 0<&-; sleep 5"])
    var pid: Int32 = 0
    let stream = runner.lines(deaf, input: input) { pid = $0 }
    try await Task.sleep(for: .milliseconds(300))
    var sent = true
    for _ in 0..<3 { sent = input.send(String(repeating: "x", count: 100_000)) && sent }  // EPIPE, not SIGPIPE or a hang
    #expect(!sent)
    runner.stop(pid: pid)
    for try await _ in stream {}
}
