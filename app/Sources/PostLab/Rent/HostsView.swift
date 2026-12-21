import PostLabCore
import SwiftUI

/// Paired hosts and their status, refreshed every 15 seconds while showing (SPEC-app-rent).
struct HostsView: View {
    let hosts: HostsModel
    @State private var adding = false
    @State private var removing: SavedHost?

    var body: some View {
        Group {
            if hosts.hosts.isEmpty {
                ContentUnavailableView {
                    Label("No hosts yet", systemImage: "desktopcomputer")
                } description: {
                    Text("On the Mac you're renting, open PostLab's menu bar menu, tick Available for "
                         + "jobs, and press Copy pairing code. Send it to yourself and paste it here.")
                } actions: {
                    Button("Add host…") { adding = true }.keyboardShortcut("n")
                }
            } else {
                List(hosts.hosts) { host in
                    HostRow(host: host, status: hosts.status(of: host.id) ?? .checking) { removing = host }
                }
            }
        }
        .navigationTitle("Hosts")
        .toolbar {
            Button { Task { await hosts.refresh() } } label: { Label("Refresh", systemImage: "arrow.clockwise") }
                .help("Check every host now")
            Button { adding = true } label: { Label("Add host…", systemImage: "plus") }
                .help("Pair with a host")
        }
        .task {
            while !Task.isCancelled {
                await hosts.refresh()
                try? await Task.sleep(for: .seconds(15))
            }
        }
        .sheet(isPresented: $adding) { AddHostSheet(hosts: hosts) }
        .confirmationDialog("Remove \(removing?.address ?? "this host")?", isPresented: Binding(
            get: { removing != nil }, set: { if !$0 { removing = nil } }), presenting: removing) { host in
            Button("Remove", role: .destructive) { hosts.remove(host.id) }
        } message: { _ in
            Text("Its key is deleted from this Mac. To use it again, pair with a new code.")
        }
    }
}

struct HostRow: View {
    let host: SavedHost
    let status: HostStatus
    let remove: () -> Void

    var body: some View {
        HStack(alignment: .firstTextBaseline, spacing: 10) {
            Circle().fill(color).frame(width: 9, height: 9).accessibilityHidden(true)
            VStack(alignment: .leading, spacing: 2) {
                Text(host.address).font(.headline).textSelection(.enabled)
                Text(detail).font(.callout).foregroundStyle(.secondary)
            }
            Spacer()
            Text(status.label).foregroundStyle(status.canTakeJobs ? .primary : .secondary)
            Button(role: .destructive, action: remove) { Image(systemName: "trash") }
                .buttonStyle(.borderless)
                .help("Remove this host")
                .accessibilityLabel("Remove \(host.address)")
        }
        .padding(.vertical, 4)
        .accessibilityElement(children: .combine)
    }

    private var color: Color {
        switch status {
        case .online where status.canTakeJobs: .green
        case .online: .orange
        case .checking: .gray
        case .offline, .badKey: .red
        }
    }

    private var detail: String {
        switch status {
        case .online(let i):
            "\(i.chip), \(Int(i.memoryGB.rounded())) GB · takes models up to "
                + "\(i.maxModelGB.formatted(.number.precision(.fractionLength(1)))) GB · macOS \(i.macos)"
        case .offline(let why): why
        case .badKey: "The host made a new key. Ask for a new pairing code and add it again."
        case .checking: "Checking…"
        }
    }
}

/// Paste a pairing code, or type an address and key.
struct AddHostSheet: View {
    let hosts: HostsModel
    @Environment(\.dismiss) private var dismiss
    @State private var code = ""
    @State private var byHand = false
    @State private var address = ""
    @State private var key = ""
    @State private var problem: String?

    var body: some View {
        Form {
            Text("Add host").font(.headline)
            if byHand {
                TextField("Address", text: $address, prompt: Text("100.101.102.103"))
                SecureField("Key", text: $key)
            } else {
                TextField("Pairing code", text: $code, prompt: Text("postlab://pair?h=…&k=…"), axis: .vertical)
                    .lineLimit(2...4)
            }
            Toggle("Enter the address and key instead", isOn: $byHand)
            if let problem {
                Label(problem, systemImage: "exclamationmark.triangle").foregroundStyle(.red)
            }
        }
        .formStyle(.grouped)
        .frame(width: 460)
        .onChange(of: byHand) { problem = nil }
        .toolbar {
            ToolbarItem(placement: .cancellationAction) { Button("Cancel") { dismiss() } }
            ToolbarItem(placement: .confirmationAction) { Button("Add", action: add) }
        }
    }

    private func add() {
        let result = byHand ? PairingCode.manual(address: address, key: key) : PairingCode.check(code)
        switch result {
        case .failure(let p):
            problem = p.message
        case .success(let c):
            do {
                try hosts.add(c)
                Task { await hosts.refresh() }
                dismiss()
            } catch {
                problem = "Couldn't save the key in the Keychain: \(error.localizedDescription)"
            }
        }
    }
}
