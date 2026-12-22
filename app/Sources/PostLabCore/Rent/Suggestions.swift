import Foundation

/// Base models offered in New fine-tune (SPEC-app-rent). `needGB` is the engine's own
/// estimate (weights × 1.5, `postlab.engine.guards`), measured from the Hub on 2026-12-21.
public struct ModelSuggestion: Identifiable, Equatable, Sendable {
    public let id: String
    public let needGB: Double

    public static let all = [
        ModelSuggestion(id: "mlx-community/Qwen2.5-0.5B-Instruct-4bit", needGB: 0.39),
        ModelSuggestion(id: "mlx-community/Qwen2.5-1.5B-Instruct-4bit", needGB: 1.21),
        ModelSuggestion(id: "mlx-community/Qwen2.5-7B-Instruct-4bit", needGB: 5.99),
    ]

    public var approxLabel: String { "~\(Int(needGB.rounded(.up))) GB" }
    public var shortName: String { String(id.split(separator: "/").last ?? Substring(id)) }

    /// The engine refuses a model whose estimate is above the host's cap.
    public func fits(_ host: HostInfo) -> Bool { needGB <= host.maxModelGB }
}

/// Every `error` code in words a renter can act on (SPEC-app-rent: Errors). The code itself
/// is shown in small text next to it.
public enum ErrorText {
    public static func message(code: String, detail: String) -> String {
        switch code {
        case "insufficient_memory": "The host doesn't have enough memory for this model. Try a smaller one."
        case "on_battery": "The host Mac was unplugged."
        case "low_battery": "The host Mac's battery got low."
        case "stopped_by_host": "The host's owner stopped this job."
        case "busy": "The host is busy with another job. Try again when it's free."
        case "unauthorized": "The host didn't accept the key. Ask for a new pairing code."
        case "unavailable": "Can't reach the host. Check that it's on and connected to Tailscale."
        case "session_not_found": "The host no longer has this job (it may have restarted). Start it again."
        case "checkpoint_not_found": "The host no longer has that checkpoint. Start the job again."
        case "nothing_to_resume": "There's no checkpoint to continue from. Start the job again."
        case "too_large": "A request was too big for the host. Try shorter examples."
        case "http_error": "The host gave an unexpected answer. Check both Macs run the same PostLab version."
        case "invalid_request": "The host refused a request: " + sentence(detail)
        case "invalid_dataset": "There's a problem with the dataset: " + sentence(detail)
        case "invalid_eval_prompts": "There's a problem with the eval prompts file: " + sentence(detail)
        default: "Something went wrong: " + sentence(detail)
        }
    }

    private static func sentence(_ s: String) -> String {
        var t = s.trimmingCharacters(in: .whitespacesAndNewlines)
        while t.hasSuffix(".") { t.removeLast() }
        return (t.isEmpty ? "no details" : t) + "."
    }
}
