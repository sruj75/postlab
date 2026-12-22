import PostLabCore
import SwiftUI

/// A finished job's data on the host (SPEC-app-rent: Try it): the banner, Try it…, and Finish.
struct HostDataSection: View {
    let jobs: JobsModel
    let hosts: HostsModel
    let id: String
    let done: ProgressEvent.Done

    @State private var finishedAt: Date?
    @State private var tryIt: TryItModel?
    @State private var confirming = false
    @State private var finishing = false
    @State private var problem: String?

    var body: some View {
        VStack(alignment: .leading, spacing: 8) {
            if let finishedAt {
                Label("Finished \(finishedAt.formatted(date: .abbreviated, time: .shortened)): this job's data "
                      + "was deleted from \(hostName). The adapter on this Mac stays.",
                      systemImage: "checkmark.seal")
                    .foregroundStyle(.secondary)
            } else if let target {
                HostDataBanner(hostName: hostName)
                HStack {
                    Button("Try it…") { tryIt = jobs.makeTryIt(target) }
                        .keyboardShortcut("t", modifiers: [.command])
                    Button("Finish and free the host…") { confirming = true }.disabled(finishing)
                    if finishing { ProgressView().controlSize(.small) }
                }
            } else if done.sessionId != nil {
                Label(whyNot, systemImage: "key.slash").foregroundStyle(.secondary)
            }
            if let problem {
                Label(problem, systemImage: "exclamationmark.triangle").foregroundStyle(.red)
            }
        }
        .onAppear { finishedAt = jobs.meta(for: id)?.finishedAt }
        .sheet(isPresented: Binding(get: { tryIt != nil }, set: { if !$0 { tryIt = nil } })) {
            if let tryIt { TryItView(model: tryIt) { confirming = true } }
        }
        .confirmationDialog("Finish this job and free \(hostName)?", isPresented: $confirming) {
            Button("Finish", role: .destructive) { Task { await finish() } }
        } message: {
            Text("This job's data is deleted from the host, so Try it won't work after this. "
                 + "The adapter on this Mac stays.")
        }
    }

    private var host: SavedHost? { jobs.meta(for: id)?.hostID.flatMap(hosts.host(withEndpointID:)) }

    /// As it's called now, or as it was when the job ran.
    private var hostName: String { host?.displayName ?? jobs.meta(for: id)?.hostName ?? "the host" }

    private var whyNot: String {
        if jobs.meta(for: id)?.hostID == nil {
            return "This job was made with an older PostLab, so it can't be tried or finished here. Its data on "
                + "the host deletes itself within 24 hours. The adapter on this Mac stays."
        }
        return host == nil ? "To try it or finish, pair with \(hostName) again in Hosts."
            : "Connecting to \(hostName)…"
    }

    /// Needs the job's session and a way to its host (from Hosts, by endpoint ID).
    private var target: TryItTarget? {
        guard let sessionID = done.sessionId, let samplerPath = done.samplerPath,
              let meta = jobs.meta(for: id),
              let host, let connection = hosts.connection(to: host.id) else { return nil }
        return TryItTarget(host: connection, hostName: hostName, baseModel: meta.baseModel,
                           sessionID: sessionID, samplerPath: samplerPath)
    }

    private func finish() async {
        guard let target else {
            problem = "Couldn't finish: \(hostName) can't be reached right now. See Hosts for why."
            return
        }
        tryIt?.stop()
        tryIt = nil
        finishing = true
        problem = nil
        switch await jobs.finish(id, target: target) {
        case .deleted, .alreadyGone: finishedAt = jobs.meta(for: id)?.finishedAt ?? Date()
        case .failed(let message): problem = "Couldn't finish: \(message)"
        }
        finishing = false
        await hosts.refresh()  // the host is free again
    }
}

struct HostDataBanner: View {
    let hostName: String

    var body: some View {
        Label("\(hostName) keeps this job's data, and takes no other job, until you finish. "
              + "(By itself: free after 30 idle minutes, deleted after 24 h.)",
              systemImage: "externaldrive.badge.icloud")
            .padding(8).frame(maxWidth: .infinity, alignment: .leading)
            .background(.blue.opacity(0.12), in: RoundedRectangle(cornerRadius: 6))
    }
}

/// Side-by-side chat: each message goes to both models; Original and Fine-tuned answer in
/// two columns. Closing the sheet stops the helper.
struct TryItView: View {
    let model: TryItModel
    let finish: () -> Void
    @Environment(\.dismiss) private var dismiss
    @State private var text = ""
    @State private var startProblem: String?
    @FocusState private var typing: Bool

    var body: some View {
        VStack(alignment: .leading, spacing: 12) {
            HStack {
                Text("Try it").font(.title2.bold())
                Spacer()
                Button("Finish…") {
                    dismiss()
                    finish()
                }
                Button("Done") { dismiss() }.keyboardShortcut(.cancelAction)
            }
            HostDataBanner(hostName: model.target.hostName)
            ScrollViewReader { proxy in
                ScrollView {
                    Grid(alignment: .topLeading, horizontalSpacing: 16, verticalSpacing: 10) {
                        GridRow {
                            // Flexible cells split the width evenly, even before any answer.
                            Text("Original").bold().frame(maxWidth: .infinity, alignment: .leading)
                            Text("Fine-tuned").bold().frame(maxWidth: .infinity, alignment: .leading)
                        }
                        ForEach(model.exchanges) { e in
                            GridRow {
                                Text(e.prompt).font(.headline).gridCellColumns(2)
                            }
                            .id(e.id)
                            GridRow {
                                answer(e.base, e).frame(maxWidth: .infinity, alignment: .leading)
                                answer(e.finetuned, e).frame(maxWidth: .infinity, alignment: .leading)
                            }
                            Divider().gridCellUnsizedAxes(.horizontal)
                        }
                    }
                    .textSelection(.enabled)
                    .frame(maxWidth: .infinity, alignment: .leading)
                }
                // Show the newest prompt at the top: when it's sent, and again when its answers
                // arrive (they can be taller than the spinner they replace).
                .onChange(of: model.exchanges.count) { showLatest(proxy) }
                .onChange(of: model.exchanges.last?.isWaiting) { showLatest(proxy) }
            }
            if let problem = startProblem ?? model.problem {
                Label(problem, systemImage: "exclamationmark.triangle").foregroundStyle(.red)
            }
            HStack {
                TextField("Ask both models…", text: $text)
                    .textFieldStyle(.roundedBorder)
                    .focused($typing)
                    .onSubmit(send)
                Button("Send", action: send)
                    .disabled(!model.isRunning || text.trimmingCharacters(in: .whitespaces).isEmpty)
            }
        }
        .padding(20)
        // A fixed ideal size: without it the sheet grows with the chat until Send is off-screen.
        // Small enough to fit under the toolbar of the window at its default size.
        .frame(minWidth: 680, idealWidth: 760, minHeight: 360, idealHeight: 440)
        .onAppear {
            do { try model.start() } catch { startProblem = "Couldn't start the chat: \(error.localizedDescription)" }
            typing = true
        }
        .onDisappear { model.stop() }
    }

    @ViewBuilder private func answer(_ text: String?, _ e: TryItModel.Exchange) -> some View {
        if let problem = e.problem {
            Text(problem).foregroundStyle(.red)
        } else if let text {
            Text(ModelText.attributed(text))
        } else {
            ProgressView().controlSize(.small).accessibilityLabel("Waiting for the answer")
        }
    }

    private func showLatest(_ proxy: ScrollViewProxy) {
        if let last = model.exchanges.last { withAnimation { proxy.scrollTo(last.id, anchor: .top) } }
    }

    private func send() {
        if model.send(text) { text = "" }
    }
}
