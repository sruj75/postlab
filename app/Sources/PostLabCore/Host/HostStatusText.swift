import Foundation

/// How each sharing state reads, in the window and in the menu (SPEC-app-window).
extension HostModel.Status {
    public var title: String {
        switch self {
        case .off: "Not sharing"
        case .starting: "Starting…"
        case .available: "Ready for a job"
        case .training: "Working on a friend's job"
        case .paused: "Paused: on battery"
        case .lowBattery: "Paused: battery low"
        case .error: "Sharing stopped"
        }
    }

    public var detail: String {
        switch self {
        case .off: "Turn this on to let a friend run fine-tune jobs on this Mac."
        case .starting: "This takes a few seconds."
        case .available: "A friend with your pairing code can start a job at any time."
        case .training: "This Mac stays awake until the job ends."
        case .paused: "Plug in to take jobs, or allow jobs on battery under Limits."
        case .lowBattery: "Plug in to take jobs."
        case .error(let message): message
        }
    }

    /// The sidebar's badge.
    public var badge: String? {
        switch self {
        case .off: nil
        case .starting, .available: "On"
        case .training: "Training"
        case .paused, .lowBattery: "Paused"
        case .error: "Error"
        }
    }

    /// Beside the menu bar icon: only what the owner should notice at a glance.
    public var menuBarText: String? {
        switch self {
        case .training, .paused, .lowBattery: badge
        default: nil
        }
    }
}
