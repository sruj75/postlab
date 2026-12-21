import AppKit
import PostLabCore
import SwiftUI

/// The menu bar icon follows Host mode's state (SPEC-app-host: Menu bar icon states).
/// Paused (on battery) arrives with T20.
enum HostIcon {
    static func symbol(_ status: HostModel.Status) -> String {
        switch status {
        case .off: "cpu"
        case .starting, .available: "cpu.fill"
        case .training: "bolt.horizontal.circle.fill"
        case .error: "exclamationmark.triangle"
        }
    }
}

/// Host mode's part of the menu bar menu: the toggle, pairing, the current job and this Mac.
struct HostMenu: View {
    let host: HostModel
    let runtimeReady: Bool

    var body: some View {
        Toggle("Available for jobs", isOn: Binding(
            get: { host.isAvailable }, set: { host.setAvailable($0) }))
            .disabled(!runtimeReady)
        Text(statusLine)
        if let notice = host.notice { Text(notice) }

        if host.isAvailable {
            Divider()
            Text("Pairing")
            if let code = host.pairingCode {
                Text("Address: \(code.baseURL.absoluteString)")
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
        Text("This Mac: \(ThisMac.chip), \(Int(ThisMac.memoryGB.rounded())) GB")
    }

    private var statusLine: String {
        switch host.status {
        case .off: runtimeReady ? "Off" : "Finish setup first"
        case .starting: "Starting…"
        case .available: "Waiting for a job"
        case .training: "Training a job"
        case .error(let message): String(message.prefix(160))
        }
    }

    private func elapsed(since start: Date) -> String {
        let s = max(0, Int(Date().timeIntervalSince(start)))
        return String(format: "%d:%02d", s / 60, s % 60)
    }
}
