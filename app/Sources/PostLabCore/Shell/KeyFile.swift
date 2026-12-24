import Foundation

/// API keys handed to child processes through a `0600` file (never argv or env, SPEC-app-shell).
/// Pass the file in `Command.deleteAfterExit` so it goes away when the child exits.
public enum KeyFile {
    public static func generate() -> String {
        var bytes = [UInt8](repeating: 0, count: 32)
        let status = SecRandomCopyBytes(kSecRandomDefault, bytes.count, &bytes)
        precondition(status == errSecSuccess, "SecRandomCopyBytes failed")
        return Data(bytes).base64EncodedString()
            .replacingOccurrences(of: "+", with: "-").replacingOccurrences(of: "/", with: "_")
            .replacingOccurrences(of: "=", with: "")
    }

    /// Writes `key` to a new file in `directory` (made `0700`). The file is created `0600` by
    /// `open(2)` itself, so it is never readable by anyone else, not even for a moment.
    public static func write(_ key: String, in directory: URL) throws -> URL {
        let fm = FileManager.default
        try fm.createDirectory(at: directory, withIntermediateDirectories: true)
        try fm.setAttributes([.posixPermissions: 0o700], ofItemAtPath: directory.path)
        let url = directory.appendingPathComponent("\(UUID().uuidString).key")
        let fd = open(url.path, O_WRONLY | O_CREAT | O_EXCL | O_NOFOLLOW | O_CLOEXEC, 0o600)
        guard fd >= 0 else { throw POSIXError(POSIXErrorCode(rawValue: errno) ?? .EIO) }
        let handle = FileHandle(fileDescriptor: fd, closeOnDealloc: true)
        do {
            try handle.write(contentsOf: Data(key.utf8))
            try handle.close()
        } catch {
            try? fm.removeItem(at: url)
            throw error
        }
        return url
    }

    public static func remove(_ url: URL) { try? FileManager.default.removeItem(at: url) }

    /// At launch: remove key files left behind by a crash. Children read their key once at
    /// startup, so this never pulls a key from under a running one.
    public static func sweep(in directory: URL) {
        let names = (try? FileManager.default.contentsOfDirectory(atPath: directory.path)) ?? []
        for name in names where name.hasSuffix(".key") {
            remove(directory.appendingPathComponent(name))
        }
    }
}
