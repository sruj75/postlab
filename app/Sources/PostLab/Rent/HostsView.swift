import PostLabCore
import SwiftUI

/// Paired hosts and their status, refreshed every 15 seconds while showing (SPEC-app-rent).
struct HostsView: View {
    let state: AppState
    private var hosts: HostsModel { state.hosts }
    @State private var adding = false
    @State private var removing: SavedHost?
    @State private var pairingAgain: SavedHost?
    @State private var renaming: SavedHost?
    @State private var newName = ""

    var body: some View {
        Group {
            if hosts.hosts.isEmpty {
                ContentUnavailableView {
                    Label("No hosts yet", systemImage: "desktopcomputer")
                } description: {
                    Text("On your friend's Mac, open PostLab → Share this Mac, turn it on and press Copy "
                         + "pairing code. They send you the code, and you paste it here.")
                } actions: {
                    Button("Add host…") { adding = true }.keyboardShortcut("n")
                }
            } else {
                List(hosts.hosts) { host in
                    HostRow(host: host, status: hosts.status(of: host.id) ?? .checking,
                            holding: state.jobs.unfinishedJob(on: host.endpointID),
                            path: hosts.path(to: host.id),
                            openJob: { state.open(job: $0) },
                            pairAgain: { pairingAgain = host },
                            rename: { newName = host.name ?? ""; renaming = host },
                            remove: { removing = host })
                }
            }
        }
        .toolbar {
            Button { Task { await hosts.refresh() } } label: { Label("Refresh", systemImage: "arrow.clockwise") }
                .help("Check every host now")
            Button { adding = true } label: { Label("Add host…", systemImage: "plus") }
                .help("Pair with a host")
        }
        // Again whenever a link comes up, so a new host's status shows without waiting 15 seconds.
        .task(id: hosts.linkedCount) {
            state.jobs.reload()
            while !Task.isCancelled {
                await hosts.refresh()
                try? await Task.sleep(for: .seconds(15))
            }
        }
        .sheet(isPresented: $adding) { AddHostSheet(hosts: hosts) }
        .sheet(item: $pairingAgain) { AddHostSheet(hosts: hosts, pairingAgain: $0) }
        .alert("Rename host", isPresented: Binding(get: { renaming != nil }, set: { if !$0 { renaming = nil } }),
               presenting: renaming) { host in
            TextField("Name", text: $newName)
            Button("Rename") { hosts.rename(host.id, to: newName) }
            Button("Cancel", role: .cancel) {}
        } message: { _ in
            Text("Only you see this name. Leave it empty to use the Mac's chip and memory.")
        }
        .confirmationDialog("Remove \(removing?.displayName ?? "this host")?", isPresented: Binding(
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
    /// Our own done job that still keeps this host busy.
    let holding: JobSummary?
    let path: HostPath?
    let openJob: (String) -> Void
    let pairAgain: () -> Void
    let rename: () -> Void
    let remove: () -> Void

    var body: some View {
        HStack(alignment: .firstTextBaseline, spacing: 10) {
            Circle().fill(color).frame(width: 9, height: 9).accessibilityHidden(true)
            VStack(alignment: .leading, spacing: 2) {
                Text(host.displayName).font(.headline).textSelection(.enabled)
                Text(detail).font(.callout).foregroundStyle(.secondary)
                if let holding, status.isBusy { UnfinishedJobNote(job: holding, open: openJob) }
            }
            Spacer()
            VStack(alignment: .trailing, spacing: 2) {
                Text(status.label).foregroundStyle(status.canTakeJobs ? .primary : .secondary)
                if case .online = status, let path {
                    Text(path == .direct ? "Direct" : "Through a relay (slower)")
                        .font(.callout).foregroundStyle(.secondary)
                }
            }
            if status == .pairAgain { Button("Pair again…", action: pairAgain) }
            Button(action: rename) { Image(systemName: "pencil") }
                .buttonStyle(.borderless)
                .help("Rename this host")
                .accessibilityLabel("Rename \(host.displayName)")
            Button(role: .destructive, action: remove) { Image(systemName: "trash") }
                .buttonStyle(.borderless)
                .help("Remove this host")
                .accessibilityLabel("Remove \(host.displayName)")
        }
        .padding(.vertical, 4)
    }

    private var color: Color {
        switch status {
        case .online where status.canTakeJobs: .green
        case .online: .orange
        case .checking: .gray
        case .pairAgain: .orange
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
        case .pairAgain: "PostLab now connects a new way. Ask for a new pairing code."
        case .checking: "Connecting…"
        }
    }
}

/// Why a host is busy when it's our own job, with the way to it.
struct UnfinishedJobNote: View {
    let job: JobSummary
    let open: (String) -> Void

    var body: some View {
        HStack(alignment: .firstTextBaseline, spacing: 8) {
            Label("Your last job there is done. Finish it to free this host.", systemImage: "hourglass").font(.callout)
            Button("Open job") { open(job.id) }.controlSize(.small)
        }
    }
}

/// Paste a pairing code. `pairingAgain` is a host from 0.2 that needs a new one.
struct AddHostSheet: View {
    let hosts: HostsModel
    var pairingAgain: SavedHost?
    @Environment(\.dismiss) private var dismiss
    @State private var code = ""
    @State private var name = ""
    @State private var problem: String?

    var body: some View {
        Form {
            Text(pairingAgain.map { "Pair with \($0.displayName) again" } ?? "Add host").font(.headline)
            Text(pairingAgain == nil
                 ? "Your friend gets the code from Share this Mac in their PostLab."
                 : "PostLab now connects a new way, from any network. Your friend updates PostLab too, "
                     + "then sends you a new code from Share this Mac.")
                .font(.callout).foregroundStyle(.secondary)
                .fixedSize(horizontal: false, vertical: true)
            HStack(alignment: .firstTextBaseline) {
                TextField("Pairing code", text: $code, prompt: Text("postlab://pair?n=…&k=…"), axis: .vertical)
                    .lineLimit(2...4)
                PasteButton(payloadType: String.self) { strings in
                    if let first = strings.first { code = first }
                }
            }
            TextField("Name", text: $name, prompt: Text("Its chip and memory, if left empty"))
            if let problem {
                Label(problem, systemImage: "exclamationmark.triangle").foregroundStyle(.red)
            }
        }
        .formStyle(.grouped)
        .frame(width: 460)
        .toolbar {
            ToolbarItem(placement: .cancellationAction) { Button("Cancel") { dismiss() } }
            ToolbarItem(placement: .confirmationAction) { Button("Add", action: add) }
        }
    }

    private func add() {
        switch PairingCode.check(code) {
        case .failure(let p):
            problem = p.message
        case .success(let c):
            do {
                try hosts.add(c, name: name, replacing: pairingAgain?.id)
                Task { await hosts.refresh() }
                dismiss()
            } catch {
                problem = "Couldn't save the key in the Keychain: \(error.localizedDescription)"
            }
        }
    }
}
