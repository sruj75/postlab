import Foundation
import Observation

/// Self-test (SPEC-app-shell): run Host and Rent against each other on this Mac.
/// Starts the engine on a random localhost port, runs `sl_basic` against it, collects the loss
/// curve, then stops the engine and deletes the throwaway key, whatever happened.
@MainActor @Observable
public final class SelfTestModel {
    public enum Phase: Equatable, Sendable {
        case idle, startingEngine, training, finished
        case failed(String)
    }

    public struct LossPoint: Identifiable, Equatable, Sendable {
        public let step: Int
        public let loss: Double
        public var id: Int { step }
    }

    public private(set) var phase: Phase = .idle
    public private(set) var points: [LossPoint] = []
    public private(set) var started: ProgressEvent.Started?
    public private(set) var done: ProgressEvent.Done?
    public private(set) var skippedLines = 0
    public var isRunning: Bool { phase == .startingEngine || phase == .training }

    private let runner: ProcessRunner
    private let makeCommand: @Sendable (String, [String]) -> Command
    private let dataset: URL
    private let runDirectory: URL
    private var currentTask: Task<Void, Never>?

    public init(runner: ProcessRunner, makeCommand: @escaping @Sendable (String, [String]) -> Command,
                dataset: URL, runDirectory: URL) {
        self.runner = runner
        self.makeCommand = makeCommand
        self.dataset = dataset
        self.runDirectory = runDirectory
    }

    public func start(steps: Int) {
        guard !isRunning else { return }
        currentTask = Task { await run(steps: steps) }
    }

    public func cancel() { currentTask?.cancel() }

    public func run(steps: Int) async {
        points = []
        started = nil
        done = nil
        skippedLines = 0
        phase = .startingEngine
        let keyURL: URL
        do {
            keyURL = try KeyFile.write(KeyFile.generate(), in: runDirectory)
        } catch {
            phase = .failed("could not write key file: \(error.localizedDescription)")
            return
        }
        defer { KeyFile.remove(keyURL) }

        let (signals, signal) = AsyncStream<EngineSignal>.makeStream()
        let engine = Task { [runner, makeCommand] in
            let cmd = makeCommand("postlab.engine", ["--key-file", keyURL.path, "--port", "0"])
            do {
                // Keep draining the engine's stdout for its whole life, or it blocks on a full pipe.
                for try await line in runner.lines(cmd) {
                    if let port = EngineLine.readyPort(line) { signal.yield(.ready(port)) }
                }
                signal.yield(.exited("engine exited"))
            } catch let ProcessFailure.exited(code, tail) {
                signal.yield(.exited("engine exited with code \(code): \(tail.suffix(600))"))
            } catch {
                signal.yield(.exited("engine failed to start: \(error)"))
            }
            signal.finish()
        }
        defer { engine.cancel() }

        var port: Int?
        for await s in signals {
            if case .ready(let p) = s { port = p } else if case .exited(let why) = s {
                phase = .failed(why)
            }
            break
        }
        guard let port, !Task.isCancelled else {
            if case .startingEngine = phase { phase = .failed("cancelled") }
            return
        }

        phase = .training
        // A fresh job folder each run; --close-at-end leaves nothing behind on the host.
        let jobDir = runDirectory.appendingPathComponent("selftest-job", isDirectory: true)
        try? FileManager.default.removeItem(at: jobDir)
        let recipe = makeCommand("postlab.recipes.sl_basic", [
            "--host", "http://127.0.0.1:\(port)", "--key-file", keyURL.path,
            "--data", dataset.path, "--steps", String(steps),
            "--out", jobDir.path, "--close-at-end",
        ])
        do {
            for try await line in runner.lines(recipe) {
                guard let event = try? ProgressEvent.decode(line) else {
                    skippedLines += 1  // logged in the recipe's stderr log; never fatal
                    continue
                }
                apply(event)
            }
            if case .training = phase {
                phase = Task.isCancelled ? .failed("cancelled") : .failed("job ended without a result")
            }
        } catch let ProcessFailure.exited(code, tail) {
            if case .training = phase { phase = .failed("job exited with code \(code): \(tail.suffix(600))") }
        } catch {
            phase = .failed("job failed: \(error)")
        }
    }

    private func apply(_ event: ProgressEvent) {
        switch event {
        case .started(let s): started = s
        case .step(let s): points.append(LossPoint(step: s.step, loss: s.loss))
        case .done(let d):
            done = d
            phase = .finished
        case .error(let e): phase = .failed("\(e.code): \(e.message)")
        default: break
        }
    }
}

enum EngineSignal: Sendable {
    case ready(Int)
    case exited(String)
}

/// The engine's own stdout lines (JSON log), not the recipes progress protocol.
public enum EngineLine {
    private struct Line: Decodable { let event: String; let port: Int? }

    public static func readyPort(_ line: String) -> Int? {
        guard let l = try? JSONDecoder().decode(Line.self, from: Data(line.utf8)),
              l.event == "engine_ready" else { return nil }
        return l.port
    }
}

/// Throwaway API keys handed to child processes through a 0600 file (never argv or env).
public enum KeyFile {
    public static func generate() -> String {
        var bytes = [UInt8](repeating: 0, count: 32)
        let status = SecRandomCopyBytes(kSecRandomDefault, bytes.count, &bytes)
        precondition(status == errSecSuccess, "SecRandomCopyBytes failed")
        return Data(bytes).base64EncodedString()
            .replacingOccurrences(of: "+", with: "-").replacingOccurrences(of: "/", with: "_")
            .replacingOccurrences(of: "=", with: "")
    }

    public static func write(_ key: String, in directory: URL) throws -> URL {
        try FileManager.default.createDirectory(
            at: directory, withIntermediateDirectories: true, attributes: [.posixPermissions: 0o700])
        let url = directory.appendingPathComponent("\(UUID().uuidString).key")
        guard FileManager.default.createFile(
            atPath: url.path, contents: Data(key.utf8), attributes: [.posixPermissions: 0o600])
        else { throw CocoaError(.fileWriteUnknown) }
        return url
    }

    public static func remove(_ url: URL) { try? FileManager.default.removeItem(at: url) }
}
