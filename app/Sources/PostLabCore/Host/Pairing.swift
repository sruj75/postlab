import Foundation

/// What a renter pastes to reach a host: `postlab://pair?h=<ip>:<port>&k=<key>` (SPEC-app-host).
/// Made on Share this Mac, parsed by Add host.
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
    public static func parse(_ text: String) -> PairingCode? { try? check(text).get() }

    /// A pairing code, or what's wrong with it in words a renter can act on.
    public static func check(_ text: String) -> Result<PairingCode, PairingProblem> {
        let trimmed = text.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmed.isEmpty else { return .failure(.empty) }
        guard let parts = URLComponents(string: trimmed), parts.scheme == "postlab",
              parts.host == "pair", parts.path.isEmpty, parts.fragment == nil
        else { return .failure(.notAPairingCode) }
        let items = parts.queryItems ?? []
        let names = items.map(\.name)
        guard Set(names).isSubset(of: ["h", "k"]), Set(names).count == names.count
        else { return .failure(.notAPairingCode) }
        guard let h = items.first(where: { $0.name == "h" })?.value, !h.isEmpty
        else { return .failure(.missingAddress) }
        guard let (host, port) = hostAndPort(h, defaultPort: nil) else { return .failure(.badAddress) }
        return checkKey(items.first(where: { $0.name == "k" })?.value).map {
            PairingCode(host: host, port: port, key: $0)
        }
    }

    /// Typed in by hand: `100.101.102.103`, `…:8790` or `http://…:8790`, plus the key.
    public static func manual(address: String, key: String) -> Result<PairingCode, PairingProblem> {
        var a = address.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !a.isEmpty else { return .failure(.missingAddress) }
        if a.hasPrefix("http://") { a.removeFirst("http://".count) }
        while a.hasSuffix("/") { a.removeLast() }
        guard let (host, port) = hostAndPort(a, defaultPort: HostModel.port) else { return .failure(.badAddress) }
        return checkKey(key.trimmingCharacters(in: .whitespacesAndNewlines)).map {
            PairingCode(host: host, port: port, key: $0)
        }
    }

    private static func hostAndPort(_ text: String, defaultPort: Int?) -> (String, Int)? {
        let host: String, port: Int
        if let colon = text.lastIndex(of: ":") {
            guard let p = Int(text[text.index(after: colon)...]) else { return nil }
            host = String(text[..<colon])
            port = p
        } else {
            guard let defaultPort else { return nil }
            host = text
            port = defaultPort
        }
        guard (1...65535).contains(port), !host.isEmpty,
              host.unicodeScalars.allSatisfy(hostCharacters.contains) else { return nil }
        return (host, port)
    }

    private static func checkKey(_ key: String?) -> Result<String, PairingProblem> {
        guard let key, !key.isEmpty else { return .failure(.missingKey) }
        guard key.count >= 16, key.unicodeScalars.allSatisfy(keyCharacters.contains) else {
            return .failure(.badKey)
        }
        return .success(key)
    }
}

public enum PairingProblem: Error, Equatable, CaseIterable, Sendable {
    case empty, notAPairingCode, missingAddress, badAddress, missingKey, badKey

    public var message: String {
        switch self {
        case .empty: "Paste the pairing code from Share this Mac on your friend's PostLab."
        case .notAPairingCode:
            "That isn't a PostLab pairing code. It starts with postlab://pair and comes from "
                + "Share this Mac → Copy pairing code on your friend's PostLab."
        case .missingAddress:
            "There's no host address. Copy the pairing code again, or type the host's Tailscale address."
        case .badAddress: "The address isn't valid. It looks like 100.101.102.103 or 100.101.102.103:8790."
        case .missingKey: "There's no key. Copy the pairing code again from Share this Mac on your friend's PostLab."
        case .badKey: "The key isn't valid: it may have been cut off. Copy the pairing code again."
        }
    }
}
