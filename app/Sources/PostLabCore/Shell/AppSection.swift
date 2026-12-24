import Foundation

/// The pages of the one window (SPEC-app-window).
public enum AppSection: String, CaseIterable, Sendable {
    case newJob, jobs, hosts, share, selfTest
}

/// Whether the first question was answered, and the last page, kept in `UserDefaults`.
public final class LaunchStore {
    private let defaults: UserDefaults

    public init(defaults: UserDefaults = .standard) { self.defaults = defaults }

    /// Before 0.2.0 a Mac chose a mode instead ("host" or "rent").
    private var oldMode: String? { defaults.string(forKey: "mode") }

    public var started: Bool {
        get { defaults.bool(forKey: "started") || oldMode != nil }
        set { defaults.set(newValue, forKey: "started") }
    }

    public var section: AppSection {
        get {
            defaults.string(forKey: "section").flatMap(AppSection.init(rawValue:))
                ?? (oldMode == "host" ? .share : .hosts)
        }
        set { defaults.set(newValue.rawValue, forKey: "section") }
    }
}

/// What the main window shows.
public enum MainScreen: Equatable, Sendable {
    case welcome, setup, home

    public static func `for`(started: Bool, runtimeReady: Bool) -> MainScreen {
        guard started else { return .welcome }
        return runtimeReady ? .home : .setup
    }
}

/// Quit asks first when a job would be lost.
public enum QuitWarning {
    public static func text(friendsJob: Bool, ownJob: Bool) -> String? {
        switch (friendsJob, ownJob) {
        case (false, false): nil
        case (true, false): "Your friend's job on this Mac will stop, and they'll see an error."
        case (false, true): "Your fine-tune will stop, and its host may stay busy for up to 30 minutes. "
                + "To free it right away, cancel the job in Jobs first."
        case (true, true): "Your friend's job on this Mac and your own fine-tune will both stop."
        }
    }
}
