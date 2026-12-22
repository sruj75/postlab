import Foundation

/// The engine's JSON log lines that the host side cares about (SPEC-engine: Logging).
public enum EngineEvent: Equatable, Sendable {
    case ready(port: Int)
    /// Who this Mac is to renters, and whether they can reach it (SPEC-network).
    case network(endpointID: String, online: Bool)
    case sessionStarted(session: String, baseModel: String)
    case trainStep(session: String, step: Int, tokens: Int, loss: Double?, memoryGB: Double)
    case sessionEnded(session: String)

    private struct Line: Decodable {
        let event: String
        let port: Int?
        let endpoint_id: String?
        let online: Bool?
        let session: String?
        let base_model: String?
        let step: Int?
        let tokens: Int?
        let loss: Double?
        let memory_gb: Double?
    }

    /// Nil for any other event, and for lines that aren't JSON (e.g. a traceback).
    public static func parse(_ line: String) -> EngineEvent? {
        guard let l = try? JSONDecoder().decode(Line.self, from: Data(line.utf8)) else { return nil }
        switch l.event {
        case "engine_ready":
            guard let port = l.port else { return nil }
            return .ready(port: port)
        case "network":
            guard let id = l.endpoint_id, let online = l.online else { return nil }
            return .network(endpointID: id, online: online)
        case "session_started":
            guard let s = l.session else { return nil }
            return .sessionStarted(session: s, baseModel: l.base_model ?? "")
        case "train_step":
            guard let s = l.session, let step = l.step else { return nil }
            return .trainStep(session: s, step: step, tokens: l.tokens ?? 0, loss: l.loss,
                              memoryGB: l.memory_gb ?? 0)
        case "session_deleted", "session_expired", "session_unloaded":
            guard let s = l.session else { return nil }
            return .sessionEnded(session: s)
        default:
            return nil
        }
    }
}
