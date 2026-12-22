import Foundation

/// What a renter pastes to reach a host: `postlab://pair?n=<endpoint id>&k=<key>` (SPEC-network).
/// Made on Share this Mac, parsed by Add host. The ID stays the same on any network.
public struct PairingCode: Equatable, Sendable {
    public let endpointID: String
    public let key: String

    public init(endpointID: String, key: String) {
        self.endpointID = endpointID
        self.key = key
    }

    public var text: String { "postlab://pair?n=\(endpointID)&k=\(key)" }

    /// Keys are URL-safe base64 (`KeyFile.generate`), so they never need escaping.
    static let keyCharacters = CharacterSet(
        charactersIn: "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789-_")
    private static let idCharacters = CharacterSet(charactersIn: "0123456789abcdef")

    /// Returns nil for anything that isn't exactly a pairing code.
    public static func parse(_ text: String) -> PairingCode? { try? check(text).get() }

    /// A pairing code, or what's wrong with it in words a renter can act on. The same rules as
    /// Python's `net/code.py`: both pass `spec/fixtures/pairing_codes.json`.
    public static func check(_ text: String) -> Result<PairingCode, PairingProblem> {
        let trimmed = text.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmed.isEmpty else { return .failure(.empty) }
        guard let parts = URLComponents(string: trimmed), parts.scheme == "postlab",
              parts.host == "pair", parts.path.isEmpty, parts.fragment == nil,
              !trimmed.contains(where: \.isWhitespace)
        else { return .failure(.notAPairingCode) }
        let items = parts.queryItems ?? []
        let names = items.map(\.name)
        guard Set(names).isSubset(of: ["n", "k", "h"]), Set(names).count == names.count
        else { return .failure(.notAPairingCode) }
        func value(_ name: String) -> String { items.first { $0.name == name }?.value ?? "" }
        // 0.2 codes had an address instead of an ID.
        guard !names.contains("h") else { return .failure(.olderPostLab) }
        let id = value("n"), key = value("k")
        guard !id.isEmpty else { return .failure(.missingID) }
        guard id.count == 64, id.unicodeScalars.allSatisfy(idCharacters.contains) else { return .failure(.badID) }
        guard !key.isEmpty else { return .failure(.missingKey) }
        guard key.count >= 16, key.unicodeScalars.allSatisfy(keyCharacters.contains) else { return .failure(.badKey) }
        return .success(PairingCode(endpointID: id, key: key))
    }
}

public enum PairingProblem: String, Error, CaseIterable, Sendable {
    case empty, notAPairingCode = "not_a_pairing_code", olderPostLab = "older_postlab"
    case missingID = "missing_id", badID = "bad_id", missingKey = "missing_key", badKey = "bad_key"

    public var message: String {
        switch self {
        case .empty: "Paste the pairing code from Share this Mac on your friend's PostLab."
        case .notAPairingCode:
            "That isn't a PostLab pairing code. It starts with postlab://pair and comes from "
                + "Share this Mac → Copy pairing code on your friend's PostLab."
        case .olderPostLab:
            "This code is from an older PostLab. Update PostLab on the other Mac, then copy a new code."
        case .missingID, .missingKey:
            "Part of the code is missing. Copy it again from Share this Mac on your friend's PostLab."
        case .badID, .badKey:
            "The code isn't valid: it may have been cut off. Copy it again from Share this Mac on your friend's PostLab."
        }
    }
}
