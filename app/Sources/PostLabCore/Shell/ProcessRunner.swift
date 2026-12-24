import Foundation

/// A child process to run: absolute executable, arguments, the complete environment, and an
/// optional file that receives its stderr.
///
/// - `mergeStderr`: stderr joins the stdout line stream instead (runtime setup shows both).
/// - `deleteAfterExit`: files removed once the child has exited, however it ended (key files).
public struct Command: Sendable, Equatable {
    public var executable: URL
    public var arguments: [String]
    public var environment: [String: String]
    public var stderrLog: URL?
    public var mergeStderr: Bool
    public var deleteAfterExit: [URL]

    public init(executable: URL, arguments: [String], environment: [String: String] = [:],
                stderrLog: URL? = nil, mergeStderr: Bool = false, deleteAfterExit: [URL] = []) {
        self.executable = executable
        self.arguments = arguments
        self.environment = environment
        self.stderrLog = stderrLog
        self.mergeStderr = mergeStderr
        self.deleteAfterExit = deleteAfterExit
    }
}

/// A child's stdin, for helpers that read requests line by line (Try it's chat).
/// Writes after the child has gone return false instead of raising SIGPIPE in the app.
public final class ProcessInput: @unchecked Sendable {
    let pipe = Pipe.closeOnExec()
    private let lock = NSLock()
    private var closed = false

    public init() {
        _ = fcntl(pipe.fileHandleForWriting.fileDescriptor, F_SETNOSIGPIPE, 1)
    }

    /// Writes `line` and a newline. False once closed or when the child has exited.
    @discardableResult
    public func send(_ line: String) -> Bool {
        lock.withLock {
            guard !closed else { return false }
            do {
                try pipe.fileHandleForWriting.write(contentsOf: Data((line + "\n").utf8))
                return true
            } catch {
                return false
            }
        }
    }

    /// End of input: a well-behaved helper exits when it reads EOF.
    public func close() {
        lock.withLock {
            guard !closed else { return }
            closed = true
            try? pipe.fileHandleForWriting.close()
        }
    }
}

public enum ProcessFailure: Error, Equatable {
    case launchFailed(String)
    case exited(code: Int32, stderrTail: String)
}

/// Runs child processes and streams their stdout line by line (SPEC-app-shell: ProcessRunner).
///
/// Cancelling the consumer, or `stopAll()`, sends SIGTERM and then SIGKILL after `gracePeriod`.
/// A non-zero exit that we didn't cause ends the stream with `ProcessFailure.exited`.
public final class ProcessRunner: @unchecked Sendable {
    private let lock = NSLock()
    private var running: [Int32: ProcessBox] = [:]
    private let gracePeriod: Duration

    public init(gracePeriod: Duration = .seconds(5)) {
        self.gracePeriod = gracePeriod
    }

    public var runningPIDs: [Int32] { lock.withLock { Array(running.keys) } }

    /// `onLaunch` gets the child's pid, synchronously, once it has started. With `input`, the
    /// child's stdin is that pipe instead of /dev/null.
    public func lines(
        _ command: Command, input: ProcessInput? = nil, onLaunch: ((Int32) -> Void)? = nil
    ) -> AsyncThrowingStream<String, Error> {
        AsyncThrowingStream { continuation in
            let box = ProcessBox(Process(), cleanup: command.deleteAfterExit)
            let process = box.process
            process.executableURL = command.executable
            process.arguments = command.arguments
            process.environment = command.environment
            process.standardInput = input?.pipe ?? FileHandle.nullDevice
            // Close-on-exec on every pipe end: otherwise a sibling child launched at the same
            // moment (e.g. the engine) inherits our pipe and we never see EOF.
            let stdout = Pipe.closeOnExec()
            process.standardOutput = stdout
            let tail = StderrSink(log: command.stderrLog)
            if command.mergeStderr {
                process.standardError = stdout
                tail.finish()
            } else {
                let stderr = Pipe.closeOnExec()
                process.standardError = stderr
                stderr.fileHandleForReading.readabilityHandler = { handle in
                    let data = handle.availableData
                    if data.isEmpty {
                        handle.readabilityHandler = nil
                        tail.finish()
                    } else {
                        tail.append(data)
                    }
                }
            }
            let cleanup = command.deleteAfterExit
            do {
                try process.run()
            } catch {
                input?.close()
                Self.remove(cleanup)
                continuation.finish(throwing: ProcessFailure.launchFailed(error.localizedDescription))
                return
            }
            let pid = process.processIdentifier
            lock.withLock { running[pid] = box }
            onLaunch?(pid)
            continuation.onTermination = { [weak self] termination in
                if case .cancelled = termination { self?.stop(box) }
            }
            // Blocking reads and waitUntilExit() run on a dedicated thread, never on the shared
            // Swift concurrency pool, so one slow child can't starve another's stream.
            let reader = Thread { [weak self] in
                var pending = Data()
                let handle = stdout.fileHandleForReading
                while true {
                    let chunk = handle.availableData  // blocks until data or EOF
                    if chunk.isEmpty { break }
                    pending.append(chunk)
                    while let newline = pending.firstIndex(of: UInt8(ascii: "\n")) {
                        let line = String(decoding: pending[..<newline], as: UTF8.self)
                        pending.removeSubrange(...newline)
                        if !line.isEmpty { continuation.yield(line) }
                    }
                }
                if !pending.isEmpty { continuation.yield(String(decoding: pending, as: UTF8.self)) }
                process.waitUntilExit()
                input?.close()
                Self.remove(cleanup)
                tail.waitForEOF(timeout: 2)
                self?.lock.withLock { _ = self?.running.removeValue(forKey: pid) }
                let status = process.terminationStatus
                if box.stopRequested || (process.terminationReason == .exit && status == 0) {
                    continuation.finish()
                } else {
                    continuation.finish(throwing: ProcessFailure.exited(code: status, stderrTail: tail.text))
                }
            }
            reader.name = "postlab-process-\(pid)"
            reader.start()
        }
    }

    private static func remove(_ files: [URL]) {
        for url in files { try? FileManager.default.removeItem(at: url) }
    }

    public func stopAll() {
        for box in lock.withLock({ Array(running.values) }) { stop(box) }
    }

    /// For app quit: SIGTERM everything, wait up to `timeout`, SIGKILL whatever is left, and
    /// delete their `deleteAfterExit` files.
    /// Blocks, because after the app exits no timer of ours would fire.
    public func stopAll(waitingUpTo timeout: TimeInterval) {
        let boxes = lock.withLock { Array(running.values) }
        for box in boxes {
            box.stopRequested = true
            if box.process.isRunning { box.process.terminate() }
        }
        let deadline = Date().addingTimeInterval(timeout)
        while boxes.contains(where: { $0.process.isRunning }), Date() < deadline { usleep(20_000) }
        for box in boxes where box.process.isRunning { kill(box.process.processIdentifier, SIGKILL) }
        // The app exits as soon as this returns, maybe before the reader threads delete them.
        for box in boxes { Self.remove(box.cleanup) }
    }

    /// SIGTERM one child, and SIGKILL after `gracePeriod` (default: the runner's). Its
    /// stream keeps yielding what the child prints while it shuts down, then ends normally.
    public func stop(pid: Int32, gracePeriod: Duration? = nil) {
        guard let box = lock.withLock({ running[pid] }) else { return }
        stop(box, gracePeriod: gracePeriod)
    }

    private func stop(_ box: ProcessBox, gracePeriod: Duration? = nil) {
        box.stopRequested = true
        guard box.process.isRunning else { return }
        let pid = box.process.processIdentifier
        box.process.terminate()  // SIGTERM
        let period = gracePeriod ?? self.gracePeriod
        let grace = Double(period.components.seconds)
            + Double(period.components.attoseconds) / 1e18
        DispatchQueue.global().asyncAfter(deadline: .now() + grace) {
            if box.process.isRunning { kill(pid, SIGKILL) }
        }
    }
}

/// `Process` isn't Sendable; every access to it here is either before launch or thread-safe
/// (`isRunning`, `terminate`, `waitUntilExit`).
final class ProcessBox: @unchecked Sendable {
    let process: Process
    private let lock = NSLock()
    private var _stopRequested = false

    /// `Command.deleteAfterExit`, also removed by `stopAll(waitingUpTo:)` at quit.
    let cleanup: [URL]

    init(_ process: Process, cleanup: [URL] = []) {
        self.process = process
        self.cleanup = cleanup
    }

    var stopRequested: Bool {
        get { lock.withLock { _stopRequested } }
        set { lock.withLock { _stopRequested = newValue } }
    }
}

/// Writes stderr to the log file as it arrives and keeps the last few KB for error messages.
final class StderrSink: @unchecked Sendable {
    private let lock = NSLock()
    private var buffer = Data()
    private let file: FileHandle?
    private let eof = DispatchSemaphore(value: 0)
    private let limit = 4096

    init(log: URL?) {
        if let log {
            try? FileManager.default.createDirectory(
                at: log.deletingLastPathComponent(), withIntermediateDirectories: true)
            FileManager.default.createFile(atPath: log.path, contents: nil)
            file = try? FileHandle(forWritingTo: log)
            _ = try? file?.seekToEnd()
        } else {
            file = nil
        }
    }

    func append(_ data: Data) {
        lock.withLock {
            try? file?.write(contentsOf: data)
            buffer.append(data)
            if buffer.count > limit { buffer.removeFirst(buffer.count - limit) }
        }
    }

    func finish() {
        lock.withLock { try? file?.close() }
        eof.signal()
    }

    func waitForEOF(timeout: TimeInterval) { _ = eof.wait(timeout: .now() + timeout) }

    var text: String { lock.withLock { String(decoding: buffer, as: UTF8.self) } }
}

extension Pipe {
    static func closeOnExec() -> Pipe {
        let pipe = Pipe()
        for fd in [pipe.fileHandleForReading.fileDescriptor, pipe.fileHandleForWriting.fileDescriptor] {
            _ = fcntl(fd, F_SETFD, FD_CLOEXEC)
        }
        return pipe
    }
}
