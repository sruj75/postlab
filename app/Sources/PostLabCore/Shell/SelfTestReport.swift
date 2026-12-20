import Foundation

/// What a finished Self-test saves to `selftest-<date>.json` (SPEC-app-shell, T18 extends it).
public struct SelfTestReport: Codable, Equatable, Sendable {
    public let date: Date
    public let phase: String
    public let steps: Int
    public let firstLoss: Double?
    public let finalLoss: Double?
    public let losses: [Double]

    @MainActor public init(model: SelfTestModel, steps: Int, date: Date = Date()) {
        self.date = date
        self.steps = steps
        switch model.phase {
        case .failed(let why): phase = "failed: \(why)"
        default: phase = "\(model.phase)"
        }
        firstLoss = model.done?.firstLoss
        finalLoss = model.done?.finalLoss
        losses = model.points.map(\.loss)
    }

    public func save(in directory: URL) throws -> URL {
        try FileManager.default.createDirectory(at: directory, withIntermediateDirectories: true)
        let stamp = ISO8601DateFormatter().string(from: date).replacingOccurrences(of: ":", with: "-")
        let url = directory.appendingPathComponent("selftest-\(stamp).json")
        let encoder = JSONEncoder()
        encoder.outputFormatting = [.prettyPrinted, .sortedKeys]
        encoder.keyEncodingStrategy = .convertToSnakeCase
        encoder.dateEncodingStrategy = .iso8601
        try encoder.encode(self).write(to: url)
        return url
    }
}
