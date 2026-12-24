import Foundation

/// Where PostLab keeps things on disk (SPEC-app-shell).
public enum AppPaths {
    public static var support: URL {
        FileManager.default.urls(for: .applicationSupportDirectory, in: .userDomainMask)[0]
            .appendingPathComponent("PostLab", isDirectory: true)
    }
    public static var run: URL { support.appendingPathComponent("run", isDirectory: true) }
    /// The renter's job folders; the same place `sl_basic` uses by default.
    public static var rentJobs: URL { support.appendingPathComponent("rent/jobs", isDirectory: true) }
    public static var runtime: URL { support.appendingPathComponent("runtime", isDirectory: true) }
    /// uv's download cache, so a retried setup doesn't download everything again.
    public static var uvCache: URL {
        FileManager.default.urls(for: .cachesDirectory, in: .userDomainMask)[0]
            .appendingPathComponent("PostLab/uv", isDirectory: true)
    }
    public static var logs: URL {
        FileManager.default.homeDirectoryForCurrentUser
            .appendingPathComponent("Library/Logs/PostLab", isDirectory: true)
    }

    public static var setupLog: URL { logs.appendingPathComponent("setup.log") }

    public static func log(for module: String, date: Date = Date()) -> URL {
        let day = ISO8601DateFormatter.string(from: date, timeZone: .current, formatOptions: [.withFullDate])
        return logs.appendingPathComponent("\(module)-\(day).log")
    }
}
