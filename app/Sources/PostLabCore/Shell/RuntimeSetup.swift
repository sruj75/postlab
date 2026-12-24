import CryptoKit
import Foundation
import Observation

/// First-launch setup of the Python runtime (SPEC-app-shell: Runtime setup).
///
/// bundled `uv` → Python 3.11 → venv → hashed install of the lock plus the `postlab` wheel →
/// `stamp.json`. A missing or mismatched stamp runs setup again from the start.

/// `runtime/stamp.json`: which app and wheel the venv was built for.
public struct RuntimeStamp: Codable, Equatable, Sendable {
    public let appVersion: String
    public let wheelSHA256: String

    public init(appVersion: String, wheelSHA256: String) {
        self.appVersion = appVersion
        self.wheelSHA256 = wheelSHA256
    }

    enum CodingKeys: String, CodingKey {
        case appVersion = "app_version"
        case wheelSHA256 = "wheel_sha256"
    }

    /// nil when the file is missing or unreadable: either way, setup runs.
    public static func read(_ url: URL) -> RuntimeStamp? {
        guard let data = try? Data(contentsOf: url) else { return nil }
        return try? JSONDecoder().decode(RuntimeStamp.self, from: data)
    }

    public func write(to url: URL) throws {
        let encoder = JSONEncoder()
        encoder.outputFormatting = [.sortedKeys]
        try encoder.encode(self).write(to: url, options: .atomic)
    }
}

/// Where the runtime lives: `~/Library/Application Support/PostLab/runtime` in the app.
public struct RuntimeLayout: Sendable, Equatable {
    public let root: URL

    public init(root: URL) { self.root = root }

    public static var standard: RuntimeLayout { RuntimeLayout(root: AppPaths.runtime) }

    public var python: URL { root.appendingPathComponent("python", isDirectory: true) }
    public var venv: URL { root.appendingPathComponent("venv", isDirectory: true) }
    public var venvPython: URL { venv.appendingPathComponent("bin/python") }
    public var stamp: URL { root.appendingPathComponent("stamp.json") }
    public var requirements: URL { root.appendingPathComponent("requirements.txt") }

    public func isReady(for expected: RuntimeStamp) -> Bool {
        RuntimeStamp.read(stamp) == expected
            && FileManager.default.isExecutableFile(atPath: venvPython.path)
    }
}

/// What the app ships for setup: the pinned `uv`, the `postlab` wheel and `requirements.lock`.
public struct RuntimeBundle: Sendable, Equatable {
    public let uv: URL
    public let wheel: URL
    public let lock: URL

    public init(uv: URL, wheel: URL, lock: URL) {
        self.uv = uv
        self.wheel = wheel
        self.lock = lock
    }

    /// `Contents/Helpers/uv` and `Contents/Resources/python/{*.whl, requirements.lock}`.
    public static func inApp(_ appURL: URL) -> RuntimeBundle? {
        let contents = appURL.appendingPathComponent("Contents")
        let python = contents.appendingPathComponent("Resources/python")
        let uv = contents.appendingPathComponent("Helpers/uv")
        let lock = python.appendingPathComponent("requirements.lock")
        let wheels = ((try? FileManager.default.contentsOfDirectory(atPath: python.path)) ?? [])
            .filter { $0.hasPrefix("postlab-") && $0.hasSuffix(".whl") }
        guard wheels.count == 1, FileManager.default.isExecutableFile(atPath: uv.path),
              FileManager.default.fileExists(atPath: lock.path) else { return nil }
        return RuntimeBundle(uv: uv, wheel: python.appendingPathComponent(wheels[0]), lock: lock)
    }
}

public enum FileHash {
    public static func sha256(of url: URL) throws -> String {
        let handle = try FileHandle(forReadingFrom: url)
        defer { try? handle.close() }
        var hasher = SHA256()
        while let chunk = try handle.read(upToCount: 1 << 20), !chunk.isEmpty { hasher.update(data: chunk) }
        return hasher.finalize().map { String(format: "%02x", $0) }.joined()
    }
}

/// One setup step: a command, plus optional in-process work done just before it runs.
public struct SetupStep: Sendable {
    public let title: String
    public let command: Command
    public let prepare: (@Sendable () throws -> Void)?

    public init(title: String, command: Command, prepare: (@Sendable () throws -> Void)? = nil) {
        self.title = title
        self.command = command
        self.prepare = prepare
    }
}

public enum RuntimeSetupPlan {
    /// The three uv steps. uv gets a clean environment: no user config, our own Python and
    /// cache folders, and `--no-bin` so nothing is written to the user's `~/.local/bin`.
    public static func steps(layout: RuntimeLayout, bundle: RuntimeBundle, cache: URL, home: String,
                             wheelSHA256: String) -> [SetupStep] {
        let env = [
            "HOME": home, "PATH": "/usr/bin:/bin", "UV_NO_CONFIG": "1",
            "UV_PYTHON_INSTALL_DIR": layout.python.path, "UV_CACHE_DIR": cache.path,
        ]
        func uv(_ args: [String]) -> Command {
            Command(executable: bundle.uv, arguments: args + ["--no-progress"], environment: env,
                    mergeStderr: true)
        }
        return [
            SetupStep(title: "Install Python 3.11",
                      command: uv(["python", "install", "3.11", "--no-bin"])),
            SetupStep(title: "Create the environment",
                      command: uv(["venv", layout.venv.path, "--python", "3.11", "--managed-python", "--clear"])),
            SetupStep(
                title: "Install PostLab and MLX",
                command: uv(["pip", "install", "--python", layout.venvPython.path, "--require-hashes",
                             "-r", layout.requirements.path]),
                prepare: {
                    let lock = try String(contentsOf: bundle.lock, encoding: .utf8)
                    try FileManager.default.createDirectory(at: layout.root, withIntermediateDirectories: true)
                    try requirements(lock: lock, wheel: bundle.wheel, sha256: wheelSHA256)
                        .write(to: layout.requirements, atomically: true, encoding: .utf8)
                }),
        ]
    }

    /// The lock plus the wheel, itself pinned by hash (`--require-hashes` needs every line hashed).
    public static func requirements(lock: String, wheel: URL, sha256: String) -> String {
        let body = lock.hasSuffix("\n") || lock.isEmpty ? lock : lock + "\n"
        return body + "postlab @ \(wheel.absoluteString) --hash=sha256:\(sha256)\n"
    }
}

/// Runs the setup steps, keeps the last 50 output lines for the failure screen and appends
/// everything to `~/Library/Logs/PostLab/setup.log`.
@MainActor @Observable
public final class RuntimeSetupModel {
    public enum Phase: Equatable, Sendable {
        case idle
        case running(step: Int)
        case failed(step: Int, message: String)
        case ready
    }

    public static let keptLines = 50

    public private(set) var phase: Phase = .idle
    public private(set) var recentLines: [String] = []
    public let titles: [String]
    public let logURL: URL
    public var isRunning: Bool { if case .running = phase { true } else { false } }

    private let runner: ProcessRunner
    private let layout: RuntimeLayout
    private let expected: RuntimeStamp
    private let steps: [SetupStep]
    private var task: Task<Void, Never>?

    public init(runner: ProcessRunner, layout: RuntimeLayout, expected: RuntimeStamp,
                steps: [SetupStep], log: URL) {
        self.runner = runner
        self.layout = layout
        self.expected = expected
        self.steps = steps
        self.titles = steps.map(\.title)
        self.logURL = log
    }

    /// Skips straight to `.ready` when the stamp matches; otherwise runs setup in the background.
    public func start() {
        guard !isRunning, phase != .ready else { return }
        task = Task { await run() }
    }

    public func retry() { start() }

    public func run() async {
        if layout.isReady(for: expected) {
            phase = .ready
            return
        }
        recentLines = []
        phase = .running(step: 0)
        let log = LogAppender(logURL)
        log.write("=== PostLab runtime setup \(ISO8601DateFormatter().string(from: Date()))"
                  + " app \(expected.appVersion), wheel sha256 \(expected.wheelSHA256)")
        do {
            // Start clean: a stale venv from another version must not survive.
            let fm = FileManager.default
            try? fm.removeItem(at: layout.stamp)
            if fm.fileExists(atPath: layout.venv.path) { try fm.removeItem(at: layout.venv) }
            try fm.createDirectory(at: layout.root, withIntermediateDirectories: true)
        } catch {
            fail(0, "could not prepare \(layout.root.path): \(error.localizedDescription)", log)
            return
        }
        for (index, step) in steps.enumerated() {
            phase = .running(step: index)
            log.write("--- step \(index + 1) of \(steps.count): \(step.title)")
            log.write("$ \(step.command.executable.lastPathComponent) "
                      + step.command.arguments.joined(separator: " "))
            do {
                try step.prepare?()
                for try await line in runner.lines(step.command) {
                    let clean = line.hasSuffix("\r") ? String(line.dropLast()) : line
                    log.write(clean)
                    recentLines.append(clean)
                    if recentLines.count > Self.keptLines {
                        recentLines.removeFirst(recentLines.count - Self.keptLines)
                    }
                }
            } catch {
                fail(index, Self.describe(error, step: step), log)
                return
            }
            if Task.isCancelled {
                fail(index, "cancelled", log)
                return
            }
        }
        do {
            try expected.write(to: layout.stamp)
        } catch {
            fail(max(steps.count - 1, 0), "could not write \(layout.stamp.path): \(error.localizedDescription)", log)
            return
        }
        log.write("=== setup finished")
        phase = .ready
    }

    private func fail(_ step: Int, _ message: String, _ log: LogAppender) {
        log.write("!!! step \(step + 1) failed: \(message)")
        phase = .failed(step: step, message: message)
    }

    static func describe(_ error: Error, step: SetupStep) -> String {
        switch error {
        case ProcessFailure.exited(let code, _): "\(step.command.executable.lastPathComponent) exited with code \(code)"
        case ProcessFailure.launchFailed(let why): "could not start \(step.command.executable.path): \(why)"
        default: error.localizedDescription
        }
    }
}

/// Appends lines to a log file; failures to log never stop setup.
final class LogAppender {
    private let handle: FileHandle?

    init(_ url: URL) {
        let fm = FileManager.default
        try? fm.createDirectory(at: url.deletingLastPathComponent(), withIntermediateDirectories: true)
        if !fm.fileExists(atPath: url.path) { fm.createFile(atPath: url.path, contents: nil) }
        handle = try? FileHandle(forWritingTo: url)
        _ = try? handle?.seekToEnd()
    }

    deinit { try? handle?.close() }

    func write(_ line: String) { try? handle?.write(contentsOf: Data((line + "\n").utf8)) }
}
