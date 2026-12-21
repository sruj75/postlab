import Foundation

/// What a renter pastes to reach a host: `postlab://pair?h=<ip>:<port>&k=<key>` (SPEC-app-host).
/// Made by Host mode, parsed by Rent mode.
public struct PairingCode: Equatable, Sendable {
    public let host: String
    public let port: Int
    public let key: String

    public init(host: String, port: Int, key: String) {
        self.host = host
        self.port = port
        self.key = key
    }

    public var text: String { "postlab://pair?h=\(host):\(port)&k=\(key)" }
    public var baseURL: URL { URL(string: "http://\(host):\(port)")! }

    /// Keys are URL-safe base64 (`KeyFile.generate`), so they never need escaping.
    static let keyCharacters = CharacterSet(
        charactersIn: "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789-_")
    static let hostCharacters = CharacterSet(
        charactersIn: "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789.-")

    /// Returns nil for anything that isn't exactly a pairing code.
    public static func parse(_ text: String) -> PairingCode? {
        let trimmed = text.trimmingCharacters(in: .whitespacesAndNewlines)
        guard let parts = URLComponents(string: trimmed), parts.scheme == "postlab",
              parts.host == "pair", parts.path.isEmpty, parts.fragment == nil,
              let items = parts.queryItems, items.count == 2,
              Set(items.map(\.name)) == ["h", "k"],
              let h = items.first(where: { $0.name == "h" })?.value,
              let key = items.first(where: { $0.name == "k" })?.value
        else { return nil }
        guard key.count >= 16, key.unicodeScalars.allSatisfy(keyCharacters.contains) else { return nil }
        guard let colon = h.lastIndex(of: ":"), let port = Int(h[h.index(after: colon)...]),
              (1...65535).contains(port) else { return nil }
        let host = String(h[..<colon])
        guard !host.isEmpty, host.unicodeScalars.allSatisfy(hostCharacters.contains) else { return nil }
        return PairingCode(host: host, port: port, key: key)
    }
}
