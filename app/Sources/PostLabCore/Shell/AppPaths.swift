import Foundation

/// Where PostLab keeps things on disk (SPEC-app-shell).
public enum AppPaths {
    public static var support: URL {
        FileManager.default.urls(for: .applicationSupportDirectory, in: .userDomainMask)[0]
            .appendingPathComponent("PostLab", isDirectory: true)
    }
    public static var run: URL { support.appendingPathComponent("run", isDirectory: true) }
    public static var logs: URL {
        FileManager.default.homeDirectoryForCurrentUser
            .appendingPathComponent("Library/Logs/PostLab", isDirectory: true)
    }

    public static func log(for module: String, date: Date = Date()) -> URL {
        let day = ISO8601DateFormatter.string(from: date, timeZone: .current, formatOptions: [.withFullDate])
        return logs.appendingPathComponent("\(module)-\(day).log")
    }
}
