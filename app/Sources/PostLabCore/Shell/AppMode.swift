import Foundation

/// Host or Rent, chosen at onboarding and changeable in Settings (SPEC-app-shell).
public enum AppMode: String, CaseIterable, Sendable {
    case host, rent

    public var title: String {
        switch self {
        case .host: "Host my Mac"
        case .rent: "Rent compute"
        }
    }

    public var blurb: String {
        switch self {
        case .host: "Lend this Mac's idle GPU to a friend. PostLab lives in the menu bar."
        case .rent: "Fine-tune a model on a friend's Mac and get the adapter back."
        }
    }

    /// Host-only mode is a menu bar app (`.accessory`); Rent shows the Dock icon (`.regular`).
    public var showsDockIcon: Bool { self == .rent }

    /// Before a mode is chosen the app is a normal app, so onboarding gets a proper window.
    public static func showsDockIcon(_ mode: AppMode?) -> Bool { mode?.showsDockIcon ?? true }
}

/// The mode and whether onboarding finished, kept in `UserDefaults`.
public final class ModeStore {
    private let defaults: UserDefaults

    public init(defaults: UserDefaults = .standard) { self.defaults = defaults }

    public var mode: AppMode? {
        get { defaults.string(forKey: "mode").flatMap(AppMode.init(rawValue:)) }
        set { defaults.set(newValue?.rawValue, forKey: "mode") }
    }

    public var onboarded: Bool {
        get { defaults.bool(forKey: "onboarded") }
        set { defaults.set(newValue, forKey: "onboarded") }
    }
}

/// What the main window shows.
public enum MainScreen: Equatable, Sendable {
    case chooseMode
    case setup
    case onboardingDone(AppMode)
    case home(AppMode)

    public static func `for`(mode: AppMode?, runtimeReady: Bool, onboarded: Bool) -> MainScreen {
        guard let mode else { return .chooseMode }
        guard runtimeReady else { return .setup }
        return onboarded ? .home(mode) : .onboardingDone(mode)
    }
}
