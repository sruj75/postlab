import Foundation
import Observation

/// One fine-tune job, fed by progress events, live or read back from `progress.jsonl`
/// (SPEC-app-rent: Job view).
@MainActor @Observable
public final class JobModel: Identifiable {
    public enum Phase: Equatable, Sendable {
        case starting, running, done
        case failed(code: String, message: String)
        case cancelled
        /// No `done` or `error` line, and not running any more (e.g. the app quit mid-job).
        case stopped
    }

    public struct Point: Identifiable, Equatable, Sendable {
        public let step: Int
        public let loss: Double
        public let tokens: Int
        public let elapsed: Double
        public var id: Int { step }
    }

    public let id: String
    public internal(set) var phase: Phase = .starting
    /// Cancel was pressed; the recipe is closing its host session.
    public internal(set) var cancelling = false
    public private(set) var totalSteps: Int?
    public private(set) var points: [Point] = []
    public private(set) var checkpoints: [Int] = []
    public private(set) var resumedFrom: Int?
    private var download: ProgressEvent.Download?
    public private(set) var adapterDir: URL?
    public private(set) var compares: [ProgressEvent.Compare] = []
    public private(set) var done: ProgressEvent.Done?
    public private(set) var host: ProgressEvent.Host?
    /// Points before this index are from before the last resume: not used for the pace.
    private var paceFrom = 0
    static let paceWindow = 10

    public init(id: String) { self.id = id }

    public var isRunning: Bool { phase == .starting || phase == .running }
    public var currentStep: Int { points.last?.step ?? 0 }

    /// How much of the adapter has arrived, 0 to 1, while it's downloading.
    public var downloaded: Double? {
        guard isRunning, let d = download, d.totalBytes > 0 else { return nil }
        return Double(d.doneBytes) / Double(d.totalBytes)
    }

    public var progressText: String {
        if downloaded != nil, let d = download {
            let digits = d.totalBytes < 10_000_000 ? 1 : 0
            let mb = { (n: Int) in (Double(n) / 1e6).formatted(.number.precision(.fractionLength(digits))) }
            return "Downloading the adapter: \(mb(d.doneBytes)) of \(mb(d.totalBytes)) MB"
        }
        return totalSteps.map { "Step \(currentStep) of \($0)" } ?? "Step \(currentStep)"
    }

    private var window: ArraySlice<Point> {
        let recent = points[max(paceFrom, points.count - Self.paceWindow - 1)...]
        return recent.count >= 2 ? recent : []
    }

    public var secondsPerStep: Double? {
        guard let first = window.first, let last = window.last, last.step > first.step else { return nil }
        return (last.elapsed - first.elapsed) / Double(last.step - first.step)
    }

    public var tokensPerSecond: Double? {
        guard let first = window.first, let last = window.last, last.elapsed > first.elapsed else { return nil }
        return Double(window.dropFirst().map(\.tokens).reduce(0, +)) / (last.elapsed - first.elapsed)
    }

    /// Seconds left, while running.
    public var eta: Double? {
        guard isRunning, downloaded == nil, let total = totalSteps, let pace = secondsPerStep else { return nil }
        return Double(max(0, total - currentStep)) * pace
    }

    public var failureText: String? {
        guard case .failed(let code, let message) = phase else { return nil }
        return ErrorText.message(code: code, detail: message)
    }

    public func apply(_ event: ProgressEvent) {
        switch event {
        case .validated: break
        case .started(let s):
            totalSteps = s.steps
            host = s.host
            phase = .running
        case .step(let s):
            points.append(Point(step: s.step, loss: s.loss, tokens: s.tokens, elapsed: s.elapsedS))
            if phase == .starting { phase = .running }
        case .checkpoint(let c):
            if !checkpoints.contains(c.step) { checkpoints.append(c.step) }
        case .resumed(let r):
            // The steps after the checkpoint run again; only the new run counts. (It resumes
            // from the latest checkpoint, so no checkpoint marker needs removing.)
            points.removeAll { $0.step > r.fromStep }
            resumedFrom = r.fromStep
            paceFrom = points.count
        case .download(let d): download = d
        case .adapter(let a):
            download = nil
            adapterDir = URL(fileURLWithPath: a.dir, isDirectory: true)
        case .compare(let c): compares.append(c)
        case .done(let d):
            done = d
            phase = .done
        case .error(let e): phase = .failed(code: e.code, message: e.message)
        case .cancelled: phase = .cancelled
        }
    }

    /// A past job, from its `progress.jsonl`. Lines that don't parse are skipped.
    public static func replay(progress file: URL) throws -> JobModel {
        let text = try String(contentsOf: file, encoding: .utf8)
        let job = JobModel(id: file.deletingLastPathComponent().lastPathComponent)
        for line in text.split(whereSeparator: \.isNewline) {
            if let event = try? ProgressEvent.decode(String(line)) { job.apply(event) }
        }
        if job.isRunning { job.phase = .stopped }
        return job
    }
}
