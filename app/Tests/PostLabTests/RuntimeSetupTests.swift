import CryptoKit
import Foundation
import Testing
@testable import PostLabCore

/// A scratch runtime folder per test (a space in the path, like "Application Support").
func scratchDir() throws -> URL {
    let url = FileManager.default.temporaryDirectory
        .appendingPathComponent("pl setup \(UUID().uuidString)", isDirectory: true)
    try FileManager.default.createDirectory(at: url, withIntermediateDirectories: true)
    return url
}

/// A setup step that runs a shell snippet, so tests control output and exit codes.
func shellStep(_ title: String, _ script: String) -> SetupStep {
    SetupStep(title: title, command: Command(
        executable: URL(fileURLWithPath: "/bin/sh"), arguments: ["-c", script],
        environment: ["PATH": "/usr/bin:/bin"], mergeStderr: true))
}

let expected = RuntimeStamp(appVersion: "0.1.0", wheelSHA256: "abc123")

/// Pretend a previous setup finished: a venv interpreter plus a stamp.
func fakeInstalledRuntime(_ layout: RuntimeLayout, stamp: RuntimeStamp?) throws {
    try FileManager.default.createDirectory(
        at: layout.venvPython.deletingLastPathComponent(), withIntermediateDirectories: true)
    FileManager.default.createFile(atPath: layout.venvPython.path, contents: Data("old".utf8),
                                   attributes: [.posixPermissions: 0o755])
    try stamp?.write(to: layout.stamp)
}

@MainActor
func runSetup(_ layout: RuntimeLayout, _ steps: [SetupStep], log: URL) async -> RuntimeSetupModel {
    let model = RuntimeSetupModel(runner: ProcessRunner(), layout: layout, expected: expected,
                                  steps: steps, log: log)
    await model.run()
    return model
}

// MARK: - Stamp

@Test func stampRoundTripsWithSnakeCaseKeys() throws {
    let dir = try scratchDir()
    let url = dir.appendingPathComponent("stamp.json")
    try expected.write(to: url)
    let json = try JSONSerialization.jsonObject(with: Data(contentsOf: url)) as? [String: String]
    #expect(json == ["app_version": "0.1.0", "wheel_sha256": "abc123"])
    #expect(RuntimeStamp.read(url) == expected)
    #expect(RuntimeStamp.read(dir.appendingPathComponent("missing.json")) == nil)
    try Data("{not json".utf8).write(to: url)
    #expect(RuntimeStamp.read(url) == nil)
}

@Test func runtimeIsReadyOnlyWithAMatchingStampAndAnInterpreter() throws {
    let layout = RuntimeLayout(root: try scratchDir())
    #expect(!layout.isReady(for: expected))
    try fakeInstalledRuntime(layout, stamp: expected)
    #expect(layout.isReady(for: expected))
    #expect(!layout.isReady(for: RuntimeStamp(appVersion: "0.2.0", wheelSHA256: "abc123")))
    #expect(!layout.isReady(for: RuntimeStamp(appVersion: "0.1.0", wheelSHA256: "def456")))
    try FileManager.default.removeItem(at: layout.venvPython)
    #expect(!layout.isReady(for: expected))
}

@Test func fileSHA256MatchesCryptoKit() throws {
    let url = try scratchDir().appendingPathComponent("w.whl")
    let data = Data((0..<300_000).map { UInt8($0 % 251) })
    try data.write(to: url)
    let want = SHA256.hash(data: data).map { String(format: "%02x", $0) }.joined()
    #expect(try FileHash.sha256(of: url) == want)
}

// MARK: - Model

@MainActor @Test func matchingStampSkipsSetup() async throws {
    let root = try scratchDir()
    let layout = RuntimeLayout(root: root.appendingPathComponent("runtime"))
    try fakeInstalledRuntime(layout, stamp: expected)
    let marker = root.appendingPathComponent("ran")
    let model = await runSetup(layout, [shellStep("one", "touch '\(marker.path)'")],
                               log: root.appendingPathComponent("setup.log"))
    #expect(model.phase == .ready)
    #expect(!FileManager.default.fileExists(atPath: marker.path))
    #expect(FileManager.default.fileExists(atPath: layout.venvPython.path))
}

@MainActor @Test(arguments: [
    nil, RuntimeStamp(appVersion: "0.0.9", wheelSHA256: "abc123"),
    RuntimeStamp(appVersion: "0.1.0", wheelSHA256: "old"),
])
func missingOrMismatchedStampRunsEveryStepThenStamps(old: RuntimeStamp?) async throws {
    let root = try scratchDir()
    let layout = RuntimeLayout(root: root.appendingPathComponent("runtime"))
    try fakeInstalledRuntime(layout, stamp: old)
    let order = root.appendingPathComponent("order")
    let venvGone = root.appendingPathComponent("venv-gone")
    let steps = [
        // The old venv is removed before step 1, so nothing stale survives an upgrade.
        shellStep("one", "test -e '\(layout.venv.path)' || touch '\(venvGone.path)'; echo 1 >> '\(order.path)'"),
        shellStep("two", "echo 2 >> '\(order.path)'"),
        shellStep("three", "echo 3 >> '\(order.path)'"),
    ]
    let model = await runSetup(layout, steps, log: root.appendingPathComponent("setup.log"))
    #expect(model.phase == .ready)
    #expect(try String(contentsOf: order, encoding: .utf8) == "1\n2\n3\n")
    #expect(FileManager.default.fileExists(atPath: venvGone.path))
    #expect(RuntimeStamp.read(layout.stamp) == expected)
}

@MainActor @Test func failingStepShowsTheStepAndTheLast50Lines() async throws {
    let root = try scratchDir()
    let layout = RuntimeLayout(root: root.appendingPathComponent("runtime"))
    let log = root.appendingPathComponent("logs/setup.log")
    let third = root.appendingPathComponent("third-ran")
    let steps = [
        shellStep("Install Python", "echo fine"),
        // Interleaves stdout and stderr, like uv does when the network is down.
        shellStep("Create the environment",
                  "i=1; while [ $i -le 80 ]; do echo line $i; i=$((i+1)); done; echo 'error: dns' >&2; exit 7"),
        shellStep("Install packages", "touch '\(third.path)'"),
    ]
    let model = await runSetup(layout, steps, log: log)
    guard case .failed(let step, let message) = model.phase else {
        Issue.record("expected failure, got \(model.phase)"); return
    }
    #expect(step == 1)
    #expect(message.contains("7"))
    #expect(model.recentLines.count == 50)
    #expect(model.recentLines.first == "line 32")
    #expect(model.recentLines.last == "error: dns")
    #expect(!FileManager.default.fileExists(atPath: third.path))
    #expect(RuntimeStamp.read(layout.stamp) == nil)
    let text = try String(contentsOf: log, encoding: .utf8)
    #expect(text.contains("line 1\n"))
    #expect(text.contains("error: dns"))
    #expect(text.contains("Create the environment"))
}

@MainActor @Test func retryRunsSetupAgainFromTheStart() async throws {
    let root = try scratchDir()
    let layout = RuntimeLayout(root: root.appendingPathComponent("runtime"))
    let online = root.appendingPathComponent("online")
    let order = root.appendingPathComponent("order")
    let steps = [
        shellStep("one", "echo 1 >> '\(order.path)'"),
        shellStep("two", "test -e '\(online.path)' || { echo offline; exit 1; }; echo 2 >> '\(order.path)'"),
    ]
    let model = RuntimeSetupModel(runner: ProcessRunner(), layout: layout, expected: expected,
                                  steps: steps, log: root.appendingPathComponent("setup.log"))
    await model.run()
    guard case .failed(1, _) = model.phase else { Issue.record("\(model.phase)"); return }
    FileManager.default.createFile(atPath: online.path, contents: nil)
    model.retry()
    for _ in 0..<250 where model.phase != .ready { try await Task.sleep(for: .milliseconds(20)) }
    #expect(model.phase == .ready)
    #expect(model.recentLines.contains("offline") == false)
    #expect(try String(contentsOf: order, encoding: .utf8) == "1\n1\n2\n")
}

@MainActor @Test func aFailingPrepareFailsThatStep() async throws {
    let root = try scratchDir()
    let layout = RuntimeLayout(root: root.appendingPathComponent("runtime"))
    struct Boom: Error {}
    let steps = [
        shellStep("one", "true"),
        SetupStep(title: "two", command: shellStep("", "true").command, prepare: { throw Boom() }),
    ]
    let model = await runSetup(layout, steps, log: root.appendingPathComponent("setup.log"))
    guard case .failed(1, _) = model.phase else { Issue.record("\(model.phase)"); return }
}

@MainActor @Test func aMissingUvFailsTheFirstStep() async throws {
    let root = try scratchDir()
    let layout = RuntimeLayout(root: root.appendingPathComponent("runtime"))
    let steps = [SetupStep(title: "one", command: Command(
        executable: URL(fileURLWithPath: "/nonexistent/uv"), arguments: [], mergeStderr: true))]
    let model = await runSetup(layout, steps, log: root.appendingPathComponent("setup.log"))
    guard case .failed(0, let message) = model.phase else { Issue.record("\(model.phase)"); return }
    #expect(!message.isEmpty)
}

// MARK: - Plan

@Test func planRunsTheBundledUvWithAPinnedIsolatedEnvironment() throws {
    let root = try scratchDir()
    let layout = RuntimeLayout(root: root.appendingPathComponent("runtime"))
    let res = root.appendingPathComponent("PostLab 2.app/Contents")
    let bundle = RuntimeBundle(
        uv: res.appendingPathComponent("Helpers/uv"),
        wheel: res.appendingPathComponent("Resources/python/postlab-0.1.0-py3-none-any.whl"),
        lock: root.appendingPathComponent("requirements.lock"))
    try "httpx==0.28.1 \\\n    --hash=sha256:aaa\n".write(to: bundle.lock, atomically: true, encoding: .utf8)
    let cache = root.appendingPathComponent("cache/uv")
    let steps = RuntimeSetupPlan.steps(layout: layout, bundle: bundle, cache: cache,
                                       home: "/Users/me", wheelSHA256: "f00d")
    #expect(steps.map(\.title) == ["Install Python 3.11", "Create the environment", "Install PostLab and MLX"])
    for step in steps {
        #expect(step.command.executable == bundle.uv)
        #expect(step.command.mergeStderr)
        #expect(step.command.environment == [
            "HOME": "/Users/me", "PATH": "/usr/bin:/bin", "UV_NO_CONFIG": "1",
            "UV_PYTHON_INSTALL_DIR": layout.python.path, "UV_CACHE_DIR": cache.path,
        ])
    }
    #expect(steps[0].command.arguments == ["python", "install", "3.11", "--no-bin", "--no-progress"])
    #expect(steps[1].command.arguments == [
        "venv", layout.venv.path, "--python", "3.11", "--managed-python", "--clear", "--no-progress",
    ])
    #expect(steps[2].command.arguments == [
        "pip", "install", "--python", layout.venvPython.path, "--require-hashes",
        "-r", layout.requirements.path, "--no-progress",
    ])
    #expect(steps[0].prepare == nil && steps[1].prepare == nil)
    let prepare = try #require(steps[2].prepare)
    try prepare()
    let reqs = try String(contentsOf: layout.requirements, encoding: .utf8)
    #expect(reqs.hasPrefix("httpx==0.28.1 \\\n    --hash=sha256:aaa\n"))
    // The wheel is pinned by hash too, and its path is a percent-encoded file URL.
    #expect(reqs.hasSuffix(
        "postlab @ \(bundle.wheel.absoluteString) --hash=sha256:f00d\n"))
    #expect(reqs.contains("PostLab%202.app"))
}

@Test func runtimeModeUsesTheVenvInterpreter() {
    let layout = RuntimeLayout(root: URL(fileURLWithPath: "/rt"))
    let launcher = PythonLauncher(mode: .runtime(python: layout.venvPython), parentPID: 7,
                                  baseEnvironment: ["HOME": "/Users/me", "SECRET": "x"])
    let cmd = launcher.command(module: "postlab.engine", arguments: ["--port", "0"])
    #expect(cmd.executable.path == "/rt/venv/bin/python")
    #expect(cmd.arguments == ["-I", "-m", "postlab.engine", "--port", "0", "--parent-pid", "7"])
    #expect(cmd.environment == ["HOME": "/Users/me", "PATH": "/usr/bin:/bin",
                                "TRANSFORMERS_NO_ADVISORY_WARNINGS": "1"])
}
