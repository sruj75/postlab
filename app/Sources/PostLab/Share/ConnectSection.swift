import AppKit
import PostLabCore
import SwiftUI

/// Connect a friend: how they reach this Mac, then the pairing code (SPEC-app-window). The
/// Wi-Fi choice is the engine's `--bind-lan`, stored as `host.allowLAN`.
struct ConnectSection: View {
    let host: HostModel
    @AppStorage(HostSettings.Key.allowLAN) private var overWiFi = false
    @State private var copied = false
    @State private var confirmingNewKey = false

    var body: some View {
        Section("Connect a friend") {
            VStack(alignment: .leading, spacing: 4) {
                Picker("They reach this Mac over", selection: $overWiFi) {
                    Text("Tailscale").tag(false)
                    Text("This Wi-Fi network").tag(true)
                }
                .pickerStyle(.segmented)
                .onChange(of: overWiFi) { host.applySettings() }
                explanation
            }
            codeRow
        }
        .confirmationDialog("Make a new key?", isPresented: $confirmingNewKey) {
            Button("Make a new key", role: .destructive) { Task { await host.newKey() } }
        } message: {
            Text("Codes you've already sent stop working, and friends must pair again with a new one."
                 + (host.job == nil ? "" : " The job running now ends."))
        }
    }

    @ViewBuilder private var explanation: some View {
        if host.networkChangePending {
            Label(overWiFi
                  ? "Changes when the current job ends. Until then, friends reach this Mac over Tailscale."
                  : "Changes when the current job ends. Until then this Mac is still open on this Wi-Fi "
                      + "network, where the key travels unencrypted.", systemImage: "clock")
                .font(.callout).foregroundStyle(.secondary)
                .fixedSize(horizontal: false, vertical: true)
        } else if overWiFi {
            if host.lanAddress == nil {
                Label("This Mac isn't on a Wi-Fi or Ethernet network right now.", systemImage: "wifi.slash")
                    .font(.callout).foregroundStyle(.orange)
            } else {
                Label("Only on a network you trust: the key travels unencrypted, so anyone on it could "
                      + "read the key and use this Mac.", systemImage: "exclamationmark.triangle")
                    .font(.callout).foregroundStyle(.secondary)
                    .fixedSize(horizontal: false, vertical: true)
            }
        } else if host.tailscaleAddress == nil {
            HStack(alignment: .firstTextBaseline) {
                Text("Tailscale isn't connected on this Mac. Install it on both Macs and share a network, "
                     + "or use this Wi-Fi if your friend is on it too.")
                    .font(.callout).foregroundStyle(.secondary)
                    .fixedSize(horizontal: false, vertical: true)
                Spacer(minLength: 16)
                Link("Get Tailscale", destination: URL(string: "https://tailscale.com/download")!)
            }
        } else {
            Text("Private and encrypted, and works from anywhere.").font(.callout).foregroundStyle(.secondary)
        }
    }

    private var codeRow: some View {
        HStack(alignment: .firstTextBaseline) {
            VStack(alignment: .leading, spacing: 2) {
                Text("Pairing code")
                Text(codeHint).font(.callout).foregroundStyle(.secondary)
                    .fixedSize(horizontal: false, vertical: true)
            }
            Spacer(minLength: 16)
            Button("New key…") { confirmingNewKey = true }
            Button {
                guard let code = host.pairingCode else { return }
                Pasteboard.copy(code.text)
                copied = true
                AccessibilityNotification.Announcement("Pairing code copied").post()
            } label: {
                Label(copied ? "Copied" : "Copy pairing code", systemImage: copied ? "checkmark" : "doc.on.doc")
            }
            .buttonStyle(.borderedProminent)
            .disabled(host.pairingCode == nil)
            .task(id: copied) {
                guard copied else { return }
                try? await Task.sleep(for: .seconds(2))
                copied = false
            }
        }
    }

    private var codeHint: String {
        if let code = host.pairingCode {
            return "For \(code.host). Send it privately, like a password: your friend pastes it in "
                + "PostLab → Hosts → Add host."
        }
        if !host.isAvailable { return "Turn on sharing to get a code." }
        if host.port == nil { return "Starting…" }
        return "There's no code until this Mac is on the network chosen above."
    }
}
