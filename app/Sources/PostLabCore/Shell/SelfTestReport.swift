import Foundation

/// What a finished Self-test saves to `selftest-<date>.json` (SPEC-app-shell).
public struct SelfTestReport: Codable, Equatable, Sendable {
    public struct Answer: Codable, Equatable, Sendable {
        public let prompt, base, finetuned: String
        public let basePirate, finetunedPirate: Bool
    }

    public let date: Date
    public let appVersion: String?
    public let phase: String
    public let passed: Bool
    public let steps: Int
    public let elapsedS: Double?
    public let host: ProgressEvent.Host?
    public let checks: SelfTestChecks?
    public let firstLoss: Double?
    public let finalLoss: Double?
    public let losses: [Double]
    public let answers: [Answer]

    @MainActor public init(model: SelfTestModel, steps: Int, date: Date = Date(), appVersion: String? = nil) {
        self.date = date
        self.appVersion = appVersion
        self.steps = steps
        switch model.phase {
        case .failed(let why): phase = "failed: \(why)"
        default: phase = "\(model.phase)"
        }
        passed = model.phase == .finished && (model.checks?.passed ?? false)
        if let start = model.startedAt, let end = model.finishedAt {
            elapsedS = (end.timeIntervalSince(start) * 10).rounded() / 10
        } else {
            elapsedS = nil
        }
        host = model.started?.host
        checks = model.checks
        firstLoss = model.done?.firstLoss
        finalLoss = model.done?.finalLoss
        losses = model.points.map(\.loss)
        answers = model.answers.map {
            Answer(prompt: $0.prompt, base: $0.base, finetuned: $0.finetuned,
                   basePirate: Pirate.isPirate($0.base), finetunedPirate: Pirate.isPirate($0.finetuned))
        }
    }

    public func save(in directory: URL) throws -> URL {
        try FileManager.default.createDirectory(at: directory, withIntermediateDirectories: true)
        let formatter = ISO8601DateFormatter()
        let stamp = formatter.string(from: date).replacingOccurrences(of: ":", with: "-")
        let url = directory.appendingPathComponent("selftest-\(stamp).json")
        let encoder = JSONEncoder()
        encoder.outputFormatting = [.prettyPrinted, .sortedKeys]
        encoder.keyEncodingStrategy = .convertToSnakeCase
        encoder.dateEncodingStrategy = .iso8601
        try encoder.encode(self).write(to: url, options: .atomic)
        return url
    }

    /// When the newest saved Self-test ran and whether it passed (names sort by date).
    public struct Last: Decodable, Equatable, Sendable {
        public let date: Date
        public let passed: Bool
    }

    public static func latest(in directory: URL) -> Last? {
        let names = (try? FileManager.default.contentsOfDirectory(atPath: directory.path)) ?? []
        guard let name = names.filter({ $0.hasPrefix("selftest-") && $0.hasSuffix(".json") }).max(),
              let data = try? Data(contentsOf: directory.appendingPathComponent(name)) else { return nil }
        let decoder = JSONDecoder()
        decoder.dateDecodingStrategy = .iso8601
        return try? decoder.decode(Last.self, from: data)
    }
}
