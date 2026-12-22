import Foundation

/// One line of the recipes progress protocol (SPEC-recipes; fixture: spec/fixtures/progress.jsonl).
/// Unknown fields are ignored so Python can add fields without breaking the app.
public enum ProgressEvent: Equatable, Sendable {
    case validated(Validated)
    case started(Started)
    case step(Step)
    case checkpoint(Checkpoint)
    case resumed(Resumed)
    case download(Download)
    case adapter(Adapter)
    case compare(Compare)
    case done(Done)
    case error(Failure)
    case cancelled(Cancelled)

    public struct Validated: Codable, Equatable, Sendable { public let examples, tokens, truncated: Int }
    public struct Host: Codable, Equatable, Sendable { public let chip: String; public let memoryGb: Double }
    public struct Started: Codable, Equatable, Sendable {
        public let jobId: String
        public let steps, examples: Int
        public let host: Host?
    }
    public struct Step: Codable, Equatable, Sendable {
        public let step: Int
        public let loss: Double
        public let tokens: Int
        public let lr, elapsedS: Double
    }
    public struct Checkpoint: Codable, Equatable, Sendable { public let step: Int; public let path: String }
    public struct Resumed: Codable, Equatable, Sendable { public let fromStep: Int }
    /// The adapter on its way here: at most one a second, and always one at the end.
    public struct Download: Codable, Equatable, Sendable { public let doneBytes, totalBytes: Int }
    public struct Adapter: Codable, Equatable, Sendable { public let dir: String }
    public struct Compare: Codable, Equatable, Sendable { public let prompt, base, finetuned: String }
    public struct Done: Codable, Equatable, Sendable {
        public let firstLoss, finalLoss: Double
        public let sessionId, samplerPath: String?
    }
    public struct Failure: Codable, Equatable, Sendable { public let code, message: String }
    /// Stopped on the renter's side (Cancel); the recipe closed its host session first.
    public struct Cancelled: Codable, Equatable, Sendable { public let step: Int }

    public var name: String {
        switch self {
        case .validated: "validated"
        case .started: "started"
        case .step: "step"
        case .checkpoint: "checkpoint"
        case .resumed: "resumed"
        case .download: "download"
        case .adapter: "adapter"
        case .compare: "compare"
        case .done: "done"
        case .error: "error"
        case .cancelled: "cancelled"
        }
    }

    public enum DecodeError: Error, Equatable { case unknownEvent(String) }

    private struct Header: Decodable { let event: String }

    public static func decode(_ line: String) throws -> ProgressEvent {
        let data = Data(line.utf8)
        let decoder = JSONDecoder()
        decoder.keyDecodingStrategy = .convertFromSnakeCase
        func body<T: Decodable>(_ type: T.Type) throws -> T { try decoder.decode(type, from: data) }
        switch try decoder.decode(Header.self, from: data).event {
        case "validated": return .validated(try body(Validated.self))
        case "started": return .started(try body(Started.self))
        case "step": return .step(try body(Step.self))
        case "checkpoint": return .checkpoint(try body(Checkpoint.self))
        case "resumed": return .resumed(try body(Resumed.self))
        case "download": return .download(try body(Download.self))
        case "adapter": return .adapter(try body(Adapter.self))
        case "compare": return .compare(try body(Compare.self))
        case "done": return .done(try body(Done.self))
        case "error": return .error(try body(Failure.self))
        case "cancelled": return .cancelled(try body(Cancelled.self))
        case let other: throw DecodeError.unknownEvent(other)
        }
    }
}
