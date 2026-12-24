import Foundation
import Security

/// Host and renter keys, kept as generic passwords under one service (SPEC-app-shell: Secrets).
public struct Keychain: Sendable {
    public enum Failure: Error, Equatable {
        case status(OSStatus)
        case notText
    }

    public let service: String

    public init(service: String = "com.srujan.postlab") { self.service = service }

    public func get(_ account: String) throws -> String? {
        var query = base(account)
        query[kSecReturnData as String] = true
        query[kSecMatchLimit as String] = kSecMatchLimitOne
        var result: CFTypeRef?
        let status = SecItemCopyMatching(query as CFDictionary, &result)
        if status == errSecItemNotFound { return nil }
        guard status == errSecSuccess else { throw Failure.status(status) }
        guard let data = result as? Data, let text = String(data: data, encoding: .utf8)
        else { throw Failure.notText }
        return text
    }

    /// Adds the secret, or replaces the one already stored for `account`.
    public func set(_ secret: String, for account: String) throws {
        let data = Data(secret.utf8)
        let status = SecItemUpdate(base(account) as CFDictionary,
                                   [kSecValueData as String: data] as CFDictionary)
        if status == errSecSuccess { return }
        guard status == errSecItemNotFound else { throw Failure.status(status) }
        var add = base(account)
        add[kSecValueData as String] = data
        add[kSecAttrLabel as String] = "PostLab (\(account))"
        let added = SecItemAdd(add as CFDictionary, nil)
        guard added == errSecSuccess else { throw Failure.status(added) }
    }

    /// Removes the secret. Removing one that isn't there is not an error.
    public func delete(_ account: String) throws {
        let status = SecItemDelete(base(account) as CFDictionary)
        guard status == errSecSuccess || status == errSecItemNotFound else { throw Failure.status(status) }
    }

    private func base(_ account: String) -> [String: Any] {
        [kSecClass as String: kSecClassGenericPassword,
         kSecAttrService as String: service,
         kSecAttrAccount as String: account]
    }
}
