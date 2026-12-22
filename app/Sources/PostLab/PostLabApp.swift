import AppKit
import PostLabCore
import SwiftUI

/// App-wide UI state: the page, setup, sharing, hosts, jobs and the Self-test.
@MainActor @Observable
final class AppState {
    static let shared = AppState()

    @ObservationIgnored private let store = LaunchStore()
    var started: Bool {
        didSet { store.started = started }
    }
    var section: AppSection {
        didSet { store.section = section }
    }
    /// A job to open when Jobs shows (set by Train, and by "Open job").
    var openJob: String?
    /// "Stop sharing during a job?", asked on Share this Mac wherever it was switched off.
    var confirmingStopSharing = false
    /// The same for the menu's Stop job….
    var confirmingStopJob = false

    let setup: Result<RuntimeSetupModel, SetupUnavailable>?
    let selfTest: SelfTestModel  // creating it launches nothing
    let host: HostModel  // nor this: the engine starts only when Share this Mac is on
    let hosts = HostsModel(keys: AppEnvironment.keychain, links: LinkModel(
        runner: AppEnvironment.runner, makeCommand: AppEnvironment.makeCommand))
    let jobs = JobsModel(runner: AppEnvironment.runner, makeCommand: AppEnvironment.makeCommand,
                         jobsDirectory: AppPaths.rentJobs, runDirectory: AppPaths.run)
    let draft = NewJobDraft()
    var lastReport: URL?

    private init() {
        started = store.started
        section = store.section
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

    var screen: MainScreen { .for(started: started, runtimeReady: runtimeReady) }

    /// Returns false when it has to ask first: turning sharing off would end a friend's job.
    @discardableResult
    func setSharing(_ on: Bool) -> Bool {
        if !on, host.job != nil {
            section = .share
            confirmingStopSharing = true
            return false
        }
        host.setAvailable(on)
        return true
    }

    func open(job id: String) {
        openJob = id
        section = .jobs
    }
}

final class AppDelegate: NSObject, NSApplicationDelegate {
    func applicationDidFinishLaunching(_ notification: Notification) {
        KeyFile.sweep(in: AppPaths.run)  // left behind only if the app crashed
    }

    func applicationShouldTerminate(_ sender: NSApplication) -> NSApplication.TerminateReply {
        let state = AppState.shared
        guard let warning = QuitWarning.text(friendsJob: state.host.job != nil, ownJob: state.jobs.current != nil)
        else { return .terminateNow }
        MainWindow.activate()
        let alert = NSAlert()
        alert.messageText = "Quit PostLab?"
        alert.informativeText = warning
        alert.addButton(withTitle: "Quit")
        alert.addButton(withTitle: "Cancel")
        return alert.runModal() == .alertFirstButtonReturn ? .terminateNow : .terminateCancel
    }

    func applicationWillTerminate(_ notification: Notification) {
        AppState.shared.hosts.disconnect()
        AppEnvironment.runner.stopAll(waitingUpTo: 2)
    }

    /// Closing the window keeps PostLab, and sharing, running.
    func applicationShouldTerminateAfterLastWindowClosed(_ sender: NSApplication) -> Bool { false }
}

@main
struct PostLabApp: App {
    @NSApplicationDelegateAdaptor(AppDelegate.self) private var delegate
    @State private var state = AppState.shared

    var body: some Scene {
        Window("PostLab", id: MainWindow.id) {
            RootView(state: state).frame(minWidth: 760, minHeight: 520)
                .onAppear { MainWindow.bringToFront() }
                .onChange(of: state.runtimeReady, initial: true) { _, ready in
                    if ready { state.hosts.connect() }
                }
        }
        .defaultSize(width: 900, height: 680)
        .commands { PageCommands(state: state) }
        MenuBarExtra {
            StatusMenu(state: state)
        } label: {
            StatusIcon(status: state.host.status)
        }
    }
}

/// Settings… (⌘,) opens the page with this Mac's settings; ⌘1–⌘5 switch pages.
struct PageCommands: Commands {
    let state: AppState
    @Environment(\.openWindow) private var openWindow

    var body: some Commands {
        CommandGroup(replacing: .appSettings) {
            Button("Settings…") { show(.share) }.keyboardShortcut(",")
        }
        CommandGroup(before: .sidebar) {
            ForEach(Array(AppSection.allCases.enumerated()), id: \.element) { index, section in
                Button(section.title) { show(section) }
                    .keyboardShortcut(KeyEquivalent(Character("\(index + 1)")))
                    .disabled(state.screen != .home)
            }
            Divider()
        }
    }

    private func show(_ section: AppSection) {
        state.section = section
        openWindow(id: MainWindow.id)
    }
}

/// Brings the window to the front, on the Space the user is looking at. Since macOS 14
/// activation is cooperative and may be refused, so it's also ordered front explicitly, once
/// SwiftUI has created it. Found by its identifier: its title is the current page's.
@MainActor enum MainWindow {
    static let id = "main"

    private static var windows: [NSWindow] {
        NSApp.windows.filter { $0.identifier?.rawValue.hasPrefix(id) == true }
    }

    /// False with the dev hook POSTLAB_BACKGROUND=1: checks can drive the app without taking the
    /// focus.
    @discardableResult
    static func activate() -> Bool {
        guard AppEnvironment.env["POSTLAB_BACKGROUND"] == nil else { return false }
        NSApp.activate()
        return true
    }

    static func bringToFront() {
        guard activate() else {
            return DispatchQueue.main.async { windows.forEach { $0.orderBack(nil) } }
        }
        DispatchQueue.main.async {
            for window in windows {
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
