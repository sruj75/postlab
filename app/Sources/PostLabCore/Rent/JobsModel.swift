import Foundation
import Observation

/// What New fine-tune asks for (SPEC-app-rent).
public struct JobRequest: Equatable, Sendable {
    public var host: HostConnection
    public var hostName: String
    public var baseModel: String
    public var dataset: URL
    public var steps: Int
    public var batchSize = 4
    public var learningRate = 1e-4
    public var rank = 32

    public init(host: HostConnection, hostName: String, baseModel: String, dataset: URL, steps: Int,
                batchSize: Int = 4, learningRate: Double = 1e-4, rank: Int = 32) {
        self.host = host
        self.hostName = hostName
        self.baseModel = baseModel
        self.dataset = dataset
        self.steps = steps
        self.batchSize = batchSize
        self.learningRate = learningRate
        self.rank = rank
    }
}

/// `<job>/job.json`: what progress events don't say. No key, no dataset contents.
public struct JobMeta: Codable, Equatable, Sendable {
    public let jobID: String
    public let baseModel: String
    public let hostName: String
    /// The host's endpoint ID: its name can change, and its localhost port does. Nil from 0.2.
    public let hostID: String?
    public let datasetName: String
    public let steps: Int
    public let createdAt: Date
    /// When Finish deleted this job's data on the host (nil: still there, or expired).
    public var finishedAt: Date?

    public init(jobID: String, baseModel: String, hostName: String, hostID: String? = nil,
                datasetName: String, steps: Int, createdAt: Date, finishedAt: Date? = nil) {
        self.jobID = jobID
        self.baseModel = baseModel
        self.hostName = hostName
        self.hostID = hostID
        self.datasetName = datasetName
        self.steps = steps
        self.createdAt = createdAt
        self.finishedAt = finishedAt
    }

    enum CodingKeys: String, CodingKey {
        case jobID = "job_id", baseModel = "base_model", hostName = "host_name", hostID = "host_id"
        case datasetName = "dataset_name", steps, createdAt = "created_at", finishedAt = "finished_at"
    }

    static func coder() -> (JSONEncoder, JSONDecoder) {
        let e = JSONEncoder(), d = JSONDecoder()
        e.dateEncodingStrategy = .iso8601
        d.dateDecodingStrategy = .iso8601
        e.outputFormatting = [.prettyPrinted, .sortedKeys]
        return (e, d)
    }

    public func write(to folder: URL) throws {
        try Self.coder().0.encode(self).write(to: folder.appendingPathComponent("job.json"), options: .atomic)
    }

    public static func read(from folder: URL) -> JobMeta? {
        (try? Data(contentsOf: folder.appendingPathComponent("job.json")))
            .flatMap { try? coder().1.decode(JobMeta.self, from: $0) }
    }
}

public struct JobSummary: Identifiable, Equatable, Sendable {
    public let id: String
    public let folder: URL
    public let createdAt: Date
    public let hostName: String
    public let hostID: String?
    public let baseModel: String
    public let status: String
    public let finalLoss: Double?
    /// Done, but Finish wasn't pressed: its data is still on the host, which stays busy with it
    /// until 30 idle minutes have passed.
    public let dataOnHost: Bool
}

public enum DatasetCheck: Equatable, Sendable {
    case ok(examples: Int, tokens: Int, truncated: Int)
    case problem(String)

    public var summary: String {
        switch self {
        case .ok(let n, let tokens, let cut):
            let t = tokens >= 1000 ? "\(Int((Double(tokens) / 1000).rounded()))k" : "\(tokens)"
            return "\(n) examples · \(t) tokens · \(cut) truncated"
        case .problem(let message): return message
        }
    }
}

/// A dataset file as it is now, and the model it's for: a passed check holds until either changes.
public struct DatasetVersion: Equatable, Sendable {
    let path: String
    let modified: Date?
    let size: Int?
    let baseModel: String

    public init(file: URL, baseModel: String) {
        let facts = try? FileManager.default.attributesOfItem(atPath: file.path)
        path = file.path
        modified = facts?[.modificationDate] as? Date
        size = facts?[.size] as? Int
        self.baseModel = baseModel
    }

    /// Only a passed check is kept. A problem may have been the network, or be fixed by now.
    public static func needsCheck(_ now: DatasetVersion, last: DatasetVersion?, result: DatasetCheck?) -> Bool {
        guard case .ok = result else { return true }
        return now != last
    }
}

/// Runs `sl_basic` for New fine-tune, one job at a time, and lists past jobs from their
/// folders (SPEC-app-rent: Job view, Jobs).
@MainActor @Observable
public final class JobsModel {
    public private(set) var current: JobModel?
    public private(set) var past: [JobSummary] = []
    /// A host deletes a job's data by itself after 24 hours (SPEC-engine).
    static let hostKeepsFor: TimeInterval = 24 * 3600

    @ObservationIgnored private let runner: ProcessRunner
    @ObservationIgnored private let makeCommand: @Sendable (String, [String]) -> Command
    public let jobsDirectory: URL
    @ObservationIgnored private let runDirectory: URL
    @ObservationIgnored private var task: Task<Void, Never>?
    @ObservationIgnored private var pid: Int32?
    /// The details read so far, so an open job can still be finished if its folder is moved
    /// (Show in Finder, then a drag to the Desktop, moves it).
    @ObservationIgnored private var knownMetas: [String: JobMeta] = [:]
    /// How long Cancel lets the recipe close its host session (it waits behind the step the
    /// host is running) before it's killed.
    @ObservationIgnored private let cancelGrace: Duration

    public init(runner: ProcessRunner, makeCommand: @escaping @Sendable (String, [String]) -> Command,
                jobsDirectory: URL, runDirectory: URL, cancelGrace: Duration = .seconds(30)) {
        self.runner = runner
        self.makeCommand = makeCommand
        self.jobsDirectory = jobsDirectory
        self.runDirectory = runDirectory
        self.cancelGrace = cancelGrace
        reload()
    }

    /// Starts the job, or returns nil while another one is running.
    public func start(_ request: JobRequest) throws -> JobModel? {
        guard current == nil else { return nil }
        let id = Self.newJobID()
        let folder = jobsDirectory.appendingPathComponent(id, isDirectory: true)
        try FileManager.default.createDirectory(at: folder, withIntermediateDirectories: true)
        try JobMeta(jobID: id, baseModel: request.baseModel, hostName: request.hostName,
                    hostID: request.host.endpointID, datasetName: request.dataset.lastPathComponent, steps: request.steps, createdAt: Date())
            .write(to: folder)
        let keyFile = try KeyFile.write(request.host.key, in: runDirectory)
        var command = makeCommand("postlab.recipes.sl_basic", [
            "--host", request.host.baseURL.absoluteString, "--key-file", keyFile.path,
            "--data", request.dataset.path, "--base-model", request.baseModel,
            "--steps", String(request.steps), "--batch-size", String(request.batchSize),
            "--lr", String(request.learningRate), "--rank", String(request.rank),
            "--out", folder.path, "--job-id", id,
        ])
        command.deleteAfterExit.append(keyFile)
        let job = JobModel(id: id)
        current = job
        reload()
        var launched: Int32?
        let lines = runner.lines(command) { launched = $0 }
        pid = launched
        task = Task { [weak self] in
            do {
                for try await line in lines {
                    if let event = try? ProgressEvent.decode(line) { job.apply(event) }
                }
                if job.isRunning {
                    job.phase = job.cancelling || Task.isCancelled
                        ? .cancelled : .failed(code: "ended", message: "The job ended without a result")
                }
            } catch let ProcessFailure.exited(code, tail) {
                if job.cancelling, job.isRunning {
                    job.phase = .cancelled
                } else if job.isRunning {
                    let last = tail.split(whereSeparator: \.isNewline).last.map(String.init) ?? "exit code \(code)"
                    job.phase = .failed(code: "crashed", message: last)
                }
            } catch {
                if job.isRunning { job.phase = .failed(code: "crashed", message: "\(error)") }
            }
            self?.finished(job)
        }
        return job
    }

    /// SIGTERM the recipe and keep reading: it closes its host session (so the host is free
    /// for the next job) and says `cancelled` before it exits.
    public func cancel() {
        guard let job = current, !job.cancelling else { return }
        job.cancelling = true
        if let pid { runner.stop(pid: pid, gracePeriod: cancelGrace) } else { task?.cancel() }
    }

    private func finished(_ job: JobModel) {
        if current === job { current = nil }
        task = nil
        pid = nil
        reload()
    }

    /// `sl_basic --validate-only`: counts, or the first problem (with its line number).
    public func check(dataset: URL, baseModel: String) async -> DatasetCheck {
        let command = makeCommand("postlab.recipes.sl_basic", [
            "--validate-only", "--data", dataset.path, "--base-model", baseModel,
        ])
        var result: DatasetCheck?
        do {
            for try await line in runner.lines(command) {
                switch try? ProgressEvent.decode(line) {
                case .validated(let v): result = .ok(examples: v.examples, tokens: v.tokens, truncated: v.truncated)
                case .error(let e): result = .problem(e.message)
                default: break
                }
            }
        } catch let ProcessFailure.exited(code, tail) {
            if result == nil {
                result = .problem(tail.split(whereSeparator: \.isNewline).last.map(String.init) ?? "exit code \(code)")
            }
        } catch {
            result = .problem("Couldn't check the dataset: \(error)")
        }
        return result ?? .problem("The check ended without a result.")
    }

    public func reload() {
        let fm = FileManager.default
        let folders = (try? fm.contentsOfDirectory(at: jobsDirectory, includingPropertiesForKeys: [.creationDateKey],
                                                   options: [.skipsHiddenFiles])) ?? []
        past = folders.compactMap { folder -> JobSummary? in
            let progress = folder.appendingPathComponent("progress.jsonl")
            let running = current?.id == folder.lastPathComponent
            // A job that has just started has no progress.jsonl yet, but it's listed.
            guard let job = (try? JobModel.replay(progress: progress)) ?? (running ? current : nil) else { return nil }
            let meta = JobMeta.read(from: folder)
            let created = meta?.createdAt
                ?? (try? folder.resourceValues(forKeys: [.creationDateKey]).creationDate) ?? .distantPast
            return JobSummary(
                id: folder.lastPathComponent, folder: folder, createdAt: created,
                hostName: meta?.hostName ?? job.host?.chip ?? "?", hostID: meta?.hostID,
                baseModel: meta?.baseModel ?? "?",
                status: running ? "Running" : Self.statusText(job.phase), finalLoss: job.done?.finalLoss,
                dataOnHost: job.phase == .done && job.done?.sessionId != nil && meta != nil
                    && meta?.finishedAt == nil && created > Date().addingTimeInterval(-Self.hostKeepsFor))
        }
        .sorted { $0.createdAt > $1.createdAt }
    }

    /// Our latest done but unfinished job there: likely why a busy host is busy.
    public func unfinishedJob(on hostID: String?) -> JobSummary? {
        hostID == nil ? nil : past.first { $0.dataOnHost && $0.hostID == hostID }
    }

    public struct NotAnAdapter: LocalizedError {
        let name: String
        public var errorDescription: String? { "\u{201C}\(name)\u{201D} has other things in it. Choose another name." }
    }

    /// Copies the adapter folder to `target`. An earlier copy there is replaced (the save panel
    /// asked), but nothing else ever is: replacing deletes the folder and everything in it.
    public func saveAdapter(of id: String, to target: URL) throws {
        let fm = FileManager.default
        let source = jobsDirectory.appendingPathComponent(id, isDirectory: true).appendingPathComponent("adapter")
        guard fm.fileExists(atPath: target.path) else { return try fm.copyItem(at: source, to: target) }
        let ours = Set(try fm.contentsOfDirectory(atPath: source.path)).union([".DS_Store"])
        guard let there = try? fm.contentsOfDirectory(atPath: target.path), ours.isSuperset(of: there)
        else { throw NotAnAdapter(name: target.lastPathComponent) }
        // Copied next to it first, so a failed copy leaves the old one alone.
        let fresh = target.deletingLastPathComponent().appendingPathComponent(".\(UUID().uuidString)")
        do {
            try fm.copyItem(at: source, to: fresh)
            _ = try fm.replaceItemAt(target, withItemAt: fresh)
        } catch {
            try? fm.removeItem(at: fresh)
            throw error
        }
    }

    /// Try it for a finished job, sharing this model's runner and run folder.
    public func makeTryIt(_ target: TryItTarget) -> TryItModel {
        TryItModel(runner: runner, makeCommand: makeCommand, runDirectory: runDirectory, target: target)
    }

    public func meta(for id: String) -> JobMeta? {
        if let meta = JobMeta.read(from: jobsDirectory.appendingPathComponent(id, isDirectory: true)) {
            knownMetas[id] = meta
        }
        return knownMetas[id]
    }

    public enum FinishResult: Equatable, Sendable {
        case deleted
        case alreadyGone  // the host had forgotten it (closed before, or its 24 h cleanup)
        case failed(String)
    }

    /// Finish: `postlab.recipes.close` deletes the job's session and files on the host, and
    /// `job.json` remembers that it's done.
    public func finish(_ id: String, target: TryItTarget) async -> FinishResult {
        let keyFile: URL
        do { keyFile = try KeyFile.write(target.host.key, in: runDirectory) } catch {
            return .failed("Couldn't write the key file: \(error.localizedDescription)")
        }
        var command = makeCommand("postlab.recipes.close", [
            "--host", target.host.baseURL.absoluteString, "--key-file", keyFile.path, "--session", target.sessionID,
        ])
        command.deleteAfterExit.append(keyFile)
        var deleted: Bool?
        var failure: String?
        do {
            for try await line in runner.lines(command) {
                guard let reply = try? JSONDecoder().decode(CloseReply.self, from: Data(line.utf8)) else { continue }
                if let e = reply.error { failure = ErrorText.message(code: e.code, detail: e.message) }
                if let d = reply.deleted { deleted = d }
            }
        } catch let ProcessFailure.exited(code, tail) {
            if failure == nil { failure = tail.split(whereSeparator: \.isNewline).last.map(String.init) ?? "exit code \(code)" }
        } catch {
            failure = "\(error)"
        }
        guard let deleted, failure == nil else { return .failed(failure ?? "Finish ended without an answer.") }
        if var meta = meta(for: id) {
            meta.finishedAt = Date()
            knownMetas[id] = meta
            try? meta.write(to: jobsDirectory.appendingPathComponent(id, isDirectory: true))
        }
        reload()
        return deleted ? .deleted : .alreadyGone
    }

    private struct CloseReply: Decodable {
        struct Failure: Decodable { let code, message: String }
        let deleted: Bool?
        let error: Failure?
    }

    public struct NotAJob: Error {}

    /// Removes the job's local folder (never anything outside the jobs folder).
    public func delete(_ id: String) throws {
        guard !id.isEmpty, !id.contains("/"), !id.hasPrefix("."), current?.id != id else { throw NotAJob() }
        let folder = jobsDirectory.appendingPathComponent(id, isDirectory: true)
        guard folder.standardizedFileURL.deletingLastPathComponent().path == jobsDirectory.standardizedFileURL.path,
              FileManager.default.fileExists(atPath: folder.appendingPathComponent("progress.jsonl").path)
                || JobMeta.read(from: folder) != nil
        else { throw NotAJob() }
        try FileManager.default.removeItem(at: folder)
        knownMetas[id] = nil
        reload()
    }

    static func statusText(_ phase: JobModel.Phase) -> String {
        switch phase {
        case .done: "Done"
        case .failed: "Failed"
        case .cancelled: "Cancelled"
        case .stopped: "Stopped"
        case .starting, .running: "Running"
        }
    }

    static func newJobID(now: Date = Date()) -> String {
        let f = DateFormatter()
        f.locale = Locale(identifier: "en_US_POSIX")
        f.dateFormat = "yyyyMMdd-HHmmss"
        return "j_\(f.string(from: now))_\(String(UInt16.random(in: .min ... .max), radix: 16))"
    }
}
