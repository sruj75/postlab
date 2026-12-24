import AppKit
import PostLabCore
import SwiftUI

/// The menu bar icon follows sharing's state, with a word beside it while training or paused.
/// Training alternates two symbols, since a status item doesn't run symbol effects.
struct StatusIcon: View {
    let status: HostModel.Status

    static func symbol(_ status: HostModel.Status, frame: Int = 0) -> String {
        switch status {
        case .off: "cpu"
        case .starting, .available: "cpu.fill"
        case .training: frame % 2 == 0 ? "bolt.horizontal.circle.fill" : "bolt.horizontal.circle"
        case .paused, .lowBattery: "powerplug"
        case .error: "exclamationmark.triangle"
        }
    }

    @State private var frame = 0

    // Not TimelineView: inside a status item it re-rendered without end (Checkpoint T20:
    // 70% CPU, 8 GB, and the menu bar item vanished). A plain 1 s tick while training.
    var body: some View {
        HStack {
            Image(systemName: Self.symbol(status, frame: frame))
            if let text = status.menuBarText { Text(text) }
        }
        .accessibilityElement(children: .ignore)
        .accessibilityLabel("PostLab: \(status.title)")
        .task(id: status) {
            frame = 0
            while status == .training, !Task.isCancelled {
                try? await Task.sleep(for: .seconds(1))
                frame += 1
            }
        }
    }
}

/// A remote for the window, the same whatever page is open: the state, sharing on and off, the
/// pairing code, and a way to the window. Everything here is on Share this Mac too.
struct StatusMenu: View {
    let state: AppState
    @Environment(\.openWindow) private var openWindow
    private var host: HostModel { state.host }

    var body: some View {
        Text(statusLine)
        if let mine = state.jobs.current {
            Text("Your fine-tune: \(mine.progressText.lowercased())")
        }
        Divider()
        Toggle("Share this Mac", isOn: Binding(
            get: { host.isAvailable },
            set: { if !state.setSharing($0) { openMainWindow() } }))
            .disabled(!state.runtimeReady)
        if host.job != nil {
            Button("Stop job…") {
                state.section = .share
                state.confirmingStopJob = true
                openMainWindow()
            }
        }
        if host.isAvailable {
            if let code = host.pairingCode {
                Button("Copy pairing code") { Pasteboard.copy(code.text) }
            } else if host.port != nil {
                Button("Set up a connection…") {
                    state.section = .share
                    openMainWindow()
                }
            }
        }
        Divider()
        Button("Open PostLab") { openMainWindow() }
        Button("Quit PostLab") { NSApp.terminate(nil) }.keyboardShortcut("q")
    }

    private var statusLine: String {
        guard state.runtimeReady else { return "Finish setup in PostLab" }
        if let job = host.job { return "\(host.status.title): step \(job.step)" }
        return host.status.title
    }

    private func openMainWindow() {
        openWindow(id: MainWindow.id)
        MainWindow.bringToFront()
    }
}

enum Pasteboard {
    @MainActor static func copy(_ text: String) {
        NSPasteboard.general.clearContents()
        NSPasteboard.general.setString(text, forType: .string)
    }
}
