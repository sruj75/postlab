import AppKit
import PostLabCore
import SwiftUI

/// Process-wide services. The runner is shared so quitting stops every child.
enum AppEnvironment {
    static let runner = ProcessRunner()
    static let env = ProcessInfo.processInfo.environment

    /// Dev hook POSTLAB_SELFTEST_AUTORUN=<steps>: open and start one Self-test once onboarding
    /// is past, never again.
    @MainActor static var autorunPending = env["POSTLAB_SELFTEST_AUTORUN"] != nil

    static var bundledUV: URL? {
        let url = Bundle.main.bundleURL.appendingPathComponent("Contents/Helpers/uv")
        return FileManager.default.isExecutableFile(atPath: url.path) ? url : nil
    }

    static var appVersion: String {
        Bundle.main.infoDictionary?["CFBundleShortVersionString"] as? String ?? "dev"
    }

    /// Dev mode: `uv run` against the repo, no setup (SPEC-app-shell).
    static let devLauncher: PythonLauncher? = PythonLauncher.Mode
        .fromEnvironment(env, bundledUV: bundledUV)
        .map { PythonLauncher(mode: $0) }

    static let runtime = RuntimeLayout.standard
    static let bundle = RuntimeBundle.inApp(Bundle.main.bundleURL)

    /// nil in dev mode. `.failure` when the app bundle is missing its Python files.
    @MainActor static func makeSetup() -> Result<RuntimeSetupModel, SetupUnavailable>? {
        guard devLauncher == nil else { return nil }
        guard let bundle else { return .failure(SetupUnavailable(reason: "the app is missing its Python files")) }
        let sha: String
        do { sha = try FileHash.sha256(of: bundle.wheel) } catch {
            return .failure(SetupUnavailable(reason: "could not read \(bundle.wheel.lastPathComponent)"))
        }
        let steps = RuntimeSetupPlan.steps(
            layout: runtime, bundle: bundle, cache: AppPaths.uvCache,
            home: FileManager.default.homeDirectoryForCurrentUser.path, wheelSHA256: sha)
        return .success(RuntimeSetupModel(
            runner: runner, layout: runtime, expected: RuntimeStamp(appVersion: appVersion, wheelSHA256: sha),
            steps: steps, log: AppPaths.setupLog))
    }

    static let launcher = devLauncher ?? PythonLauncher(mode: .runtime(python: runtime.venvPython))

    static let makeCommand: @Sendable (String, [String]) -> Command = { module, args in
        launcher.command(module: module, arguments: args, stderrLog: AppPaths.log(for: module))
    }

    @MainActor static func makeSelfTest() -> SelfTestModel {
        let dataset: URL
        if case .dev(let project, _) = launcher.mode {
            dataset = project.appendingPathComponent("src/postlab/recipes/data/pirate_toy.jsonl")
        } else {
            dataset = Bundle.main.bundleURL.appendingPathComponent("Contents/Resources/pirate_toy.jsonl")
        }
        return SelfTestModel(runner: runner, makeCommand: makeCommand, dataset: dataset,
                             runDirectory: AppPaths.run)
    }

    @MainActor static func makeHost() -> HostModel {
        HostModel(runner: runner, makeCommand: makeCommand, keys: Keychain(), settings: HostSettings(),
                  runDirectory: AppPaths.run, memoryGB: ThisMac.memoryGB,
                  power: IOKitPowerSource(), sleep: IOKitSleepBlocker())
    }
}

struct SetupUnavailable: Error {
    let reason: String
}

/// App-wide UI state: the mode, onboarding progress, setup and the Self-test.
@MainActor @Observable
final class AppState {
    static let shared = AppState()

    @ObservationIgnored private let store = ModeStore()
    var mode: AppMode? {
        didSet {
            store.mode = mode
            applyDockPolicy()
            if mode != .host { host.setAvailable(false) }  // a Rent Mac isn't for hire
        }
    }
    var onboarded: Bool {
        didSet { store.onboarded = onboarded }
    }
    let setup: Result<RuntimeSetupModel, SetupUnavailable>?
    let selfTest: SelfTestModel  // creating it launches nothing
    let host: HostModel  // nor this: the engine starts only when "Available for jobs" is on
    let hosts = HostsModel(keys: Keychain())  // Rent mode's paired hosts
    let jobs = JobsModel(runner: AppEnvironment.runner, makeCommand: AppEnvironment.makeCommand,
                         jobsDirectory: AppPaths.rentJobs, runDirectory: AppPaths.run)
    var lastReport: URL?

    private init() {
        mode = store.mode
        onboarded = store.onboarded
        setup = AppEnvironment.makeSetup()
        selfTest = AppEnvironment.makeSelfTest()
        host = AppEnvironment.makeHost()
    }

    var runtimeReady: Bool {
        switch setup {
        case nil: true  // dev mode
        case .success(let model): model.phase == .ready
        case .failure: false
        }
    }

    var screen: MainScreen { .for(mode: mode, runtimeReady: runtimeReady, onboarded: onboarded) }

    /// Host-only: menu bar only, no Dock icon. Rent (or no mode yet): a regular app.
    func applyDockPolicy() {
        let policy: NSApplication.ActivationPolicy = AppMode.showsDockIcon(mode) ? .regular : .accessory
        guard NSApp.activationPolicy() != policy else { return }
        NSApp.setActivationPolicy(policy)
        NSApp.activate()
    }
}

final class AppDelegate: NSObject, NSApplicationDelegate {
    func applicationWillFinishLaunching(_ notification: Notification) {
        MainActor.assumeIsolated { AppState.shared.applyDockPolicy() }
    }

    func applicationDidFinishLaunching(_ notification: Notification) {
        KeyFile.sweep(in: AppPaths.run)  // left behind only if the app crashed
    }

    func applicationWillTerminate(_ notification: Notification) {
        AppEnvironment.runner.stopAll(waitingUpTo: 2)
    }

    /// The menu bar item stays, so closing the last window doesn't quit.
    func applicationShouldTerminateAfterLastWindowClosed(_ sender: NSApplication) -> Bool { false }
}

enum WindowID {
    static let main = "main"
    static let selfTest = "selftest"
}

@main
struct PostLabApp: App {
    @NSApplicationDelegateAdaptor(AppDelegate.self) private var delegate
    @State private var state = AppState.shared

    var body: some Scene {
        Window("PostLab", id: WindowID.main) {
            RootView(state: state).frame(minWidth: 640, minHeight: 480)
                .onAppear { WindowFront.bring("PostLab") }
        }
        Window("Self-test", id: WindowID.selfTest) {
            SelfTestView(state: state).frame(minWidth: 760, minHeight: 640)
                .onAppear { WindowFront.bring("Self-test") }
        }
        Settings {
            SettingsView(state: state)
                .onAppear { WindowFront.bring("PostLab Settings") }
        }
        MenuBarExtra {
            StatusMenu(state: state)
        } label: {
            HostIcon(status: state.mode == .host ? state.host.status : .off)
        }
    }
}

/// The main window: onboarding (mode → setup → done), then the mode's home.
struct RootView: View {
    let state: AppState
    @Environment(\.openWindow) private var openWindow

    var body: some View {
        content
            .task(id: state.screen) {
                guard AppEnvironment.autorunPending else { return }
                switch state.screen {
                case .onboardingDone, .home:
                    openWindow(id: WindowID.selfTest)
                default: break
                }
            }
    }

    @ViewBuilder private var content: some View {
        if case .failure(let why) = state.setup {
            BrokenAppView(reason: why.reason)
        } else {
            switch state.screen {
            case .chooseMode:
                ModeChoiceView { state.mode = $0 }
            case .setup:
                if case .success(let model) = state.setup {
                    RuntimeSetupView(model: model).task { model.start() }
                }
            case .onboardingDone(let mode):
                OnboardingDoneView(mode: mode) { runSelfTest in
                    state.onboarded = true
                    if runSelfTest { openWindow(id: WindowID.selfTest) }
                }
            case .home(.rent):
                RentView(state: state) { openWindow(id: WindowID.selfTest) }
            case .home(let mode):
                HomeView(mode: mode) { openWindow(id: WindowID.selfTest) }
            }
        }
    }
}

/// The menu bar item, present in both modes. Every item brings PostLab to the front first: in
/// Host mode (`.accessory`) a window opened without that appears behind the current app
/// (Checkpoint C: Settings… looked like it did nothing).
struct StatusMenu: View {
    let state: AppState
    @Environment(\.openWindow) private var openWindow
    @Environment(\.openSettings) private var openSettings

    var body: some View {
        Text(state.mode.map { "PostLab: \($0 == .host ? "Host" : "Rent") mode" } ?? "PostLab")
        if let mode = state.mode {
            let other: AppMode = mode == .host ? .rent : .host
            Button("Switch to \(other == .host ? "Host" : "Rent") mode") { state.mode = other }
        }
        if state.mode == .host {
            Divider()
            HostMenu(host: state.host, runtimeReady: state.runtimeReady)
        }
        Divider()
        Button("Open PostLab") { show("PostLab") { openWindow(id: WindowID.main) } }
        Button("Run Self-test…") { show("Self-test") { openWindow(id: WindowID.selfTest) } }
            .disabled(!state.runtimeReady)
        Button("Settings…") { show("PostLab Settings") { openSettings() } }
            .keyboardShortcut(",")
        Divider()
        Button("Quit PostLab") { NSApp.terminate(nil) }
            .keyboardShortcut("q")
    }

    private func show(_ title: String, _ open: () -> Void) {
        open()
        WindowFront.bring(title)
    }
}

/// Brings a window to the front. Since macOS 14 activation is cooperative and may be refused,
/// so the window is also ordered front explicitly, once SwiftUI has created it.
/// Checkpoint C: from the menu bar, Settings… opened behind the current app (or on another
/// Space) and looked like it did nothing.
@MainActor enum WindowFront {
    static func bring(_ title: String) {
        NSApp.activate()
        DispatchQueue.main.async {
            for window in NSApp.windows where window.title == title {
                // Open on the Space the user is looking at, even over a full-screen app.
                window.collectionBehavior.formUnion([.moveToActiveSpace, .fullScreenAuxiliary])
                window.makeKeyAndOrderFront(nil)
                window.orderFrontRegardless()
            }
        }
    }
}

struct BrokenAppView: View {
    let reason: String

    var body: some View {
        VStack(alignment: .leading, spacing: 12) {
            Text("PostLab can't start").font(.largeTitle.bold())
            Text("This copy of PostLab is incomplete: \(reason).")
            Text("Download PostLab again and replace this copy.")
        }
        .padding(24)
    }
}
