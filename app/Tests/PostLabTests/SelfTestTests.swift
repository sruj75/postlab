import Foundation
import Testing
@testable import PostLabCore

let fixtures = URL(fileURLWithPath: #filePath).deletingLastPathComponent().appendingPathComponent("Fixtures")

func tempDir() -> URL {
    let dir = FileManager.default.temporaryDirectory.appendingPathComponent("pl-\(UUID().uuidString)")
    try? FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true)
    return dir
}

/// Maps module names to the fake scripts, like PythonLauncher maps them to `uv run …`.
func fakeCommands(env: [String: String], argsFile: URL) -> @Sendable (String, [String]) -> Command {
    { module, args in
        let script = switch module {
        case "postlab.engine": "fake_engine.sh"
        case "postlab.link": "fake_link.sh"
        case "postlab.recipes.chat": "fake_chat.sh"
        case "postlab.recipes.close": "fake_close.sh"
        default: "fake_recipe.sh"
        }
        return Command(
            executable: URL(fileURLWithPath: "/bin/sh"),
            arguments: [fixtures.appendingPathComponent(script).path] + args,
            environment: ["PATH": "/usr/bin:/bin", "FAKE_ARGS_FILE": argsFile.path].merging(env) { $1 })
    }
}

@MainActor
func makeModel(env: [String: String] = [:]) -> (SelfTestModel, ProcessRunner, URL, URL) {
    let runner = ProcessRunner(gracePeriod: .milliseconds(500))
    let dir = tempDir()
    let argsFile = dir.appendingPathComponent("recipe-args")
    let model = SelfTestModel(
        runner: runner, makeCommand: fakeCommands(env: env, argsFile: argsFile),
        dataset: URL(fileURLWithPath: "/data/pirate_toy.jsonl"), runDirectory: dir)
    return (model, runner, dir, argsFile)
}

@MainActor @Test func successfulRunCollectsLossesAndCleansUp() async throws {
    let (model, runner, dir, argsFile) = makeModel()
    let jobDir = dir.appendingPathComponent("selftest-job")
    try FileManager.default.createDirectory(at: jobDir, withIntermediateDirectories: true)
    try Data("STALE-FROM-EARLIER-RUN".utf8).write(to: jobDir.appendingPathComponent("progress.jsonl"))
    await model.run(steps: 3)
    #expect(model.phase == .finished)
    #expect(model.points.map(\.loss) == [3.0, 2.0, 1.0])
    #expect(model.done?.finalLoss == 1.0)
    #expect(model.skippedLines == 1)
    let args = try String(contentsOf: argsFile, encoding: .utf8)
    #expect(args.contains("--host http://127.0.0.1:4321"))
    #expect(args.contains("--steps 3") && args.contains("--data /data/pirate_toy.jsonl"))
    #expect(args.contains("--key-file"))
    #expect(args.contains("--close-at-end"))  // Self-test leaves nothing on the host
    #expect(args.contains("--out \(jobDir.path)"))
    // The stale file from an earlier run was cleared before this run wrote its own.
    let progress = (try? String(contentsOf: jobDir.appendingPathComponent("progress.jsonl"), encoding: .utf8)) ?? ""
    #expect(!progress.contains("STALE-FROM-EARLIER-RUN"))
    try await waitUntil { runner.runningPIDs.isEmpty }  // engine stopped
    let leftovers = try FileManager.default.contentsOfDirectory(atPath: dir.path)
        .filter { $0.hasSuffix(".key") }
    #expect(leftovers.isEmpty)  // key files deleted
}

@MainActor @Test func engineAndRecipeEachGetTheirOwnKeyFileWithTheSameKey() async throws {
    let (model, runner, _, argsFile) = makeModel()
    await model.run(steps: 3)
    #expect(model.phase == .finished)
    func keyPath(_ args: String) -> String? {
        let parts = args.split(separator: " ").map(String.init)
        return parts.firstIndex(of: "--key-file").map { parts[$0 + 1] }
    }
    let engineArgs = try String(contentsOf: URL(fileURLWithPath: argsFile.path + ".engine"), encoding: .utf8)
    let recipeArgs = try String(contentsOf: argsFile, encoding: .utf8)
    let engineKey = try String(contentsOf: URL(fileURLWithPath: argsFile.path + ".engine-key"), encoding: .utf8)
    let recipeKey = try String(contentsOf: URL(fileURLWithPath: argsFile.path + ".recipe-key"), encoding: .utf8)
    #expect(engineKey.count >= 43 && engineKey == recipeKey)
    #expect(keyPath(engineArgs) != nil && keyPath(engineArgs) != keyPath(recipeArgs))
    // Neither key ever reaches the command line.
    #expect(!engineArgs.contains(engineKey) && !recipeArgs.contains(engineKey))
    try await waitUntil { runner.runningPIDs.isEmpty }
}

@MainActor @Test func recipeErrorEventFailsTheRun() async throws {
    let (model, runner, _, _) = makeModel(env: ["FAKE_RECIPE_FAIL": "1"])
    await model.run(steps: 3)
    #expect(model.phase == .failed("insufficient_memory: not enough memory"))
    #expect(model.points.count == 2)
    try await waitUntil { runner.runningPIDs.isEmpty }
}

@MainActor @Test func engineThatDiesBeforeReadyFailsWithItsStderr() async throws {
    let (model, runner, _, _) = makeModel(env: ["FAKE_ENGINE_FAIL": "1"])
    await model.run(steps: 3)
    guard case .failed(let message) = model.phase else { Issue.record("expected failure"); return }
    #expect(message.contains("No module named 'mlx'"))
    #expect(runner.runningPIDs.isEmpty)
}

@Test func keyFilesArePrivateAndRemovable() throws {
    let dir = tempDir()
    let key = KeyFile.generate()
    #expect(key.count >= 43 && !key.contains("/") && !key.contains("+"))
    let url = try KeyFile.write(key, in: dir)
    let perms = try FileManager.default.attributesOfItem(atPath: url.path)[.posixPermissions] as? Int
    #expect(perms == 0o600)
    #expect(try String(contentsOf: url, encoding: .utf8) == key)
    KeyFile.remove(url)
    #expect(!FileManager.default.fileExists(atPath: url.path))
}

@Test func engineReadyLineIsRecognized() {
    #expect(EngineLine.readyPort(#"{"event":"engine_ready","port":8790,"version":"0.1.0","pid":3}"#) == 8790)
    #expect(EngineLine.readyPort(#"{"event":"request","status":200}"#) == nil)
    #expect(EngineLine.readyPort("garbage") == nil)
}
