import Foundation
import IOKit.ps
import IOKit.pwr_mgt

/// Host mode's guardrails (SPEC-app-host): keep the Mac awake during a job, and know when
/// it runs on battery.
public enum PowerState: Equatable, Sendable {
    case ac, battery
}

@MainActor public protocol PowerSource: AnyObject {
    var state: PowerState { get }
    /// A MacBook: closing its lid sleeps it, whatever assertion we hold.
    var hasBattery: Bool { get }
    /// `onChange` runs on the main actor each time macOS reports a power source change.
    func watch(_ onChange: @escaping @MainActor (PowerState) -> Void)
}

@MainActor public protocol SleepBlocker: AnyObject {
    var isHeld: Bool { get }
    /// Idempotent: holding it twice is one assertion.
    func begin()
    func end()
}

/// `IOPSCopyPowerSourcesInfo` for the state, `IOPSNotificationCreateRunLoopSource` for changes.
@MainActor public final class IOKitPowerSource: PowerSource {
    private var handlers: [@MainActor (PowerState) -> Void] = []
    private var source: CFRunLoopSource?

    public init() {}

    public var state: PowerState {
        let info = IOPSCopyPowerSourcesInfo()?.takeRetainedValue()
        return Self.state(providing: info.flatMap { IOPSGetProvidingPowerSourceType($0)?.takeUnretainedValue() as String? })
    }

    /// From `IOPSGetProvidingPowerSourceType`: "AC Power", "Battery Power" or "Off Line".
    /// No information at all means a desktop Mac, which is always on power.
    nonisolated static func state(providing type: String?) -> PowerState {
        type == kIOPMBatteryPowerKey ? .battery : .ac
    }

    public var hasBattery: Bool {
        guard let info = IOPSCopyPowerSourcesInfo()?.takeRetainedValue(),
              let list = IOPSCopyPowerSourcesList(info)?.takeRetainedValue() as? [CFTypeRef]
        else { return false }
        return list.contains { ps in
            let desc = IOPSGetPowerSourceDescription(info, ps)?.takeUnretainedValue() as? [String: Any]
            return desc?[kIOPSTypeKey] as? String == kIOPSInternalBatteryType
        }
    }

    public func watch(_ onChange: @escaping @MainActor (PowerState) -> Void) {
        handlers.append(onChange)
        guard source == nil else { return }
        let context = Unmanaged.passUnretained(self).toOpaque()
        guard let made = IOPSNotificationCreateRunLoopSource({ context in
            guard let context else { return }
            let me = Unmanaged<IOKitPowerSource>.fromOpaque(context).takeUnretainedValue()
            MainActor.assumeIsolated { me.changed() }  // added to the main run loop below
        }, context)?.takeRetainedValue() else { return }
        source = made
        // Common modes, so a change still arrives while the menu bar menu is open.
        CFRunLoopAddSource(CFRunLoopGetMain(), made, .commonModes)
    }

    private func changed() {
        let now = state
        handlers.forEach { $0(now) }
    }
}

/// `kIOPMAssertionTypePreventUserIdleSystemSleep`, named so `pmset -g assertions` shows it.
@MainActor public final class IOKitSleepBlocker: SleepBlocker {
    public static let defaultName = "PostLab training"
    private let name: String
    private var id: IOPMAssertionID?

    public init(name: String = IOKitSleepBlocker.defaultName) { self.name = name }

    public var isHeld: Bool { id != nil }

    public func begin() {
        guard id == nil else { return }
        var made = IOPMAssertionID(0)
        let result = IOPMAssertionCreateWithName(
            kIOPMAssertionTypePreventUserIdleSystemSleep as CFString,
            IOPMAssertionLevel(kIOPMAssertionLevelOn), name as CFString, &made)
        if result == kIOReturnSuccess { id = made }
    }

    public func end() {
        guard let id else { return }
        IOPMAssertionRelease(id)
        self.id = nil
    }
}
