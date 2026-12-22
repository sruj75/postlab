import AppKit
import PostLabCore
import SwiftUI

/// Connect a friend: whether they can reach this Mac, and the pairing code (SPEC-network).
struct ConnectSection: View {
    let host: HostModel
    @State private var copied = false
    @State private var confirmingNewKey = false

    var body: some View {
        Section("Connect a friend") {
            VStack(alignment: .leading, spacing: 4) {
                if let reach = host.reach { ReachLabel(reach: reach) }
                Text("Your friend connects by an encrypted link. If it can't be direct, it passes through a "
                     + "relay that can't read it.")
                    .font(.callout).foregroundStyle(.secondary)
                    .fixedSize(horizontal: false, vertical: true)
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
        if host.pairingCode != nil {
            return "It works on any network until you make a new key. Send it privately, like a password: "
                + "your friend pastes it in PostLab → Hosts → Add host."
        }
        return host.isAvailable ? "Starting…" : "Turn on sharing to get a code."
    }
}

private struct ReachLabel: View {
    let reach: HostModel.Reach

    var body: some View {
        switch reach {
        case .reachable:
            Label { Text("Reachable from anywhere") } icon: {
                Image(systemName: "checkmark.circle.fill").foregroundStyle(.green)
            }
        case .connecting:
            Label("Connecting…", systemImage: "ellipsis.circle").foregroundStyle(.secondary)
        case .offline:
            Label("No internet connection: a friend can't reach this Mac", systemImage: "wifi.slash")
                .foregroundStyle(.orange)
        }
    }
}
