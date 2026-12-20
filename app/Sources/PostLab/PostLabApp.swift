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

    @MainActor static func makeSelfTest() -> SelfTestModel {
        let launcher: PythonLauncher
        let dataset: URL
        if let devLauncher, case .dev(let project, _) = devLauncher.mode {
            launcher = devLauncher
            dataset = project.appendingPathComponent("src/postlab/recipes/data/pirate_toy.jsonl")
        } else {
            launcher = PythonLauncher(mode: .runtime(python: runtime.venvPython))
            dataset = Bundle.main.bundleURL.appendingPathComponent("Contents/Resources/pirate_toy.jsonl")
        }
        return SelfTestModel(
            runner: runner,
            makeCommand: { module, args in
                launcher.command(module: module, arguments: args, stderrLog: AppPaths.log(for: module))
            },
            dataset: dataset,
            runDirectory: AppPaths.run)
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
        }
    }
    var onboarded: Bool {
        didSet { store.onboarded = onboarded }
    }
    let setup: Result<RuntimeSetupModel, SetupUnavailable>?
    let selfTest: SelfTestModel  // creating it launches nothing
    var lastReport: URL?

    private init() {
        mode = store.mode
        onboarded = store.onboarded
        setup = AppEnvironment.makeSetup()
        selfTest = AppEnvironment.makeSelfTest()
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
        NSApp.activate(ignoringOtherApps: true)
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
        }
        Window("Self-test", id: WindowID.selfTest) {
            SelfTestView(state: state).frame(minWidth: 760, minHeight: 640)
        }
        Settings {
            SettingsView(state: state)
        }
        MenuBarExtra("PostLab", systemImage: "cpu") {
            StatusMenu(state: state)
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
            case .home(let mode):
                HomeView(mode: mode) { openWindow(id: WindowID.selfTest) }
            }
        }
    }
}

/// The menu bar item, present in both modes.
struct StatusMenu: View {
    let state: AppState
    @Environment(\.openWindow) private var openWindow

    var body: some View {
        Text(state.mode.map { "PostLab: \($0 == .host ? "Host" : "Rent") mode" } ?? "PostLab")
        Divider()
        Button("Open PostLab") { show(WindowID.main) }
        Button("Run Self-test…") { show(WindowID.selfTest) }
            .disabled(!state.runtimeReady)
        SettingsLink { Text("Settings…") }
            .keyboardShortcut(",")
        Divider()
        Button("Quit PostLab") { NSApp.terminate(nil) }
            .keyboardShortcut("q")
    }

    private func show(_ id: String) {
        openWindow(id: id)
        NSApp.activate(ignoringOtherApps: true)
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
