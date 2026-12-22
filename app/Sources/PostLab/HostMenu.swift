import AppKit
import PostLabCore
import SwiftUI

/// The menu bar icon follows Host mode's state (SPEC-app-host: Menu bar icon states).
/// Training alternates two symbols, since a status item doesn't run symbol effects.
struct HostIcon: View {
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
        Image(systemName: Self.symbol(status, frame: frame))
            .accessibilityLabel(status == .training ? "PostLab: training" : "PostLab")
            .task(id: status) {
                frame = 0
                while status == .training, !Task.isCancelled {
                    try? await Task.sleep(for: .seconds(1))
                    frame += 1
                }
            }
    }
}

/// Host mode's part of the menu bar menu: the toggle, pairing, the current job and this Mac.
struct HostMenu: View {
    let host: HostModel
    let runtimeReady: Bool

    var body: some View {
        Toggle("Available for jobs", isOn: Binding(
            get: { host.isAvailable },
            set: { on in
                host.setAvailable(on)
                if host.showLidNotice { DispatchQueue.main.async { LidNotice.show(host) } }
            }))
            .disabled(!runtimeReady)
        Text(statusLine)
        if let notice = host.notice { Text(notice) }

        if host.isAvailable {
            Divider()
            Text("Pairing")
            if let code = host.pairingCode {
                Text("Address: \(code.baseURL.absoluteString)")
                if host.pairingOverLAN { Text("On the LAN: the key travels unencrypted") }
                Button("Copy pairing code") {
                    NSPasteboard.general.clearContents()
                    NSPasteboard.general.setString(code.text, forType: .string)
                }
            } else if host.port != nil {
                Button("Tailscale not found → Get Tailscale") {
                    NSWorkspace.shared.open(URL(string: "https://tailscale.com/download")!)
                }
            }
            Button("New key") { Task { await host.newKey() } }
                .help("Renters paired with the old key must pair again.")
        }

        if let job = host.job {
            Divider()
            Text("Current job: \(job.baseModel.split(separator: "/").last.map(String.init) ?? job.baseModel)")
            Text("Step \(job.step) · \(job.tokens.formatted()) tokens · \(elapsed(since: job.startedAt))")
            Text("Memory in use: \(job.memoryGB.formatted(.number.precision(.fractionLength(1)))) GB")
            Button("Stop job") { Task { await host.stopJob() } }
        }

        Divider()
        Text("This Mac: \(ThisMac.chip), \(Int(ThisMac.memoryGB.rounded())) GB, "
             + (host.powerState == .battery ? "on battery" : "on power adapter"))
    }

    private var statusLine: String {
        switch host.status {
        case .off: runtimeReady ? "Off" : "Finish setup first"
        case .starting: "Starting…"
        case .available: "Waiting for a job"
        case .training: "Training a job"
        case .paused: "Paused: on battery. Plug in to take jobs."
        case .lowBattery: "Paused: battery low. Plug in to take jobs."
        case .error(let message): String(message.prefix(160))
        }
    }

    private func elapsed(since start: Date) -> String {
        let s = max(0, Int(Date().timeIntervalSince(start)))
        return String(format: "%d:%02d", s / 60, s % 60)
    }
}

/// SPEC-app-host: closing a MacBook's lid sleeps it even with the keep-awake assertion.
@MainActor enum LidNotice {
    static func show(_ host: HostModel) {
        NSApp.activate()
        let alert = NSAlert()
        alert.messageText = "Keep the lid open while hosting"
        alert.informativeText = "Keep the lid open, or use an external display, while hosting. "
            + "PostLab keeps this Mac awake during a job, but closing the lid still puts it to sleep."
        alert.addButton(withTitle: "OK")
        alert.runModal()
        host.dismissLidNotice()
    }
}
