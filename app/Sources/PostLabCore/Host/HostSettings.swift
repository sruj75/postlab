import Foundation

/// Host settings (SPEC-app-host: Settings), kept in UserDefaults. Nothing secret lives here.
public final class HostSettings: @unchecked Sendable {  // UserDefaults is thread-safe
    public static let capRange = 25...90
    /// The UserDefaults keys, shared with the Settings window's `@AppStorage`.
    public enum Key {
        public static let cap = "host.memoryCapPercent"
        public static let onlyOnPower = "host.onlyOnPower"
        public static let allowLAN = "host.allowLAN"
        static let lidNoticeShown = "host.lidNoticeShown"
    }

    private let defaults: UserDefaults

    public init(defaults: UserDefaults = .standard) {
        self.defaults = defaults
        defaults.register(defaults: [Key.cap: 75, Key.onlyOnPower: true, Key.allowLAN: false])
    }

    public var memoryCapPercent: Int {
        get { defaults.integer(forKey: Key.cap).clamped(to: Self.capRange) }
        set { defaults.set(newValue.clamped(to: Self.capRange), forKey: Key.cap) }
    }
    public var onlyOnPower: Bool {
        get { defaults.bool(forKey: Key.onlyOnPower) }
        set { defaults.set(newValue, forKey: Key.onlyOnPower) }
    }
    public var allowLAN: Bool {
        get { defaults.bool(forKey: Key.allowLAN) }
        set { defaults.set(newValue, forKey: Key.allowLAN) }
    }
    public var lidNoticeShown: Bool {
        get { defaults.bool(forKey: Key.lidNoticeShown) }
        set { defaults.set(newValue, forKey: Key.lidNoticeShown) }
    }
}

extension Comparable {
    func clamped(to range: ClosedRange<Self>) -> Self { min(max(self, range.lowerBound), range.upperBound) }
}
