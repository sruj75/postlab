import PostLabCore
import SwiftUI
import UniformTypeIdentifiers

/// What's filled in on New fine-tune. Kept outside the view, so looking at another page
/// doesn't clear it.
@MainActor @Observable
final class NewJobDraft {
    var hostID: UUID?
    var baseModel = ModelSuggestion.all[0].id
    var dataset: URL?
    var check: DatasetCheck?
    /// The dataset (as it was) and model that `check` is about.
    var checkedFor: DatasetVersion?
    /// Counts choices, so choosing the same file again, after fixing it, checks it again.
    private(set) var choice = 0
    var steps = 100
    var batchSize = 4
    var learningRate = 1e-4
    var rank = 32

    func choose(_ file: URL) {
        dataset = file
        choice += 1
    }
}

/// New fine-tune (SPEC-app-rent): host, base model, dataset, steps, and Advanced.
struct NewJobView: View {
    let state: AppState
    @Bindable var draft: NewJobDraft
    private var hosts: HostsModel { state.hosts }
    private var jobs: JobsModel { state.jobs }

    @State private var checking = false
    @State private var choosingFile = false
    @State private var addingHost = false
    @State private var problem: String?

    var body: some View {
        Form {
            hostSection
            Section("Base model") {
                TextField("Model", text: $draft.baseModel, prompt: Text("mlx-community/…"))
                ForEach(ModelSuggestion.all) { m in
                    let fits = hostInfo.map(m.fits) ?? true
                    Button {
                        draft.baseModel = m.id
                    } label: {
                        HStack {
                            Image(systemName: draft.baseModel == m.id ? "checkmark.circle.fill" : "circle")
                                .accessibilityHidden(true)
                            Text(m.shortName)
                            Spacer()
                            Text(fits ? m.approxLabel : "\(m.approxLabel): too big for this host")
                                .foregroundStyle(.secondary)
                        }
                        .contentShape(Rectangle())
                    }
                    .buttonStyle(.plain)
                    .disabled(!fits)
                    .accessibilityAddTraits(draft.baseModel == m.id ? .isSelected : [])
                    .accessibilityLabel("\(m.shortName), needs \(m.approxLabel)\(fits ? "" : ", too big for this host")")
                }
            }
            Section("Dataset") {
                HStack {
                    Text(draft.dataset?.lastPathComponent ?? "No file chosen")
                        .foregroundStyle(draft.dataset == nil ? .secondary : .primary)
                    Spacer()
                    Button("Use sample") { draft.choose(AppEnvironment.sampleDataset) }
                        .help("118 examples that teach a model to talk like a pirate")
                    Button("Choose…") { choosingFile = true }
                }
                if checking {
                    ProgressView().controlSize(.small)
                } else if let check = draft.check {
                    switch check {
                    case .ok: Label(check.summary, systemImage: "checkmark.circle").foregroundStyle(.green)
                    case .problem(let p): Label(p, systemImage: "exclamationmark.triangle").foregroundStyle(.red)
                    }
                }
                Text("A .jsonl file: one example per line, as \"messages\" or \"prompt\"/\"completion\".")
                    .font(.callout).foregroundStyle(.secondary)
            }
            Section {
                Stepper("Steps: \(draft.steps)", value: $draft.steps, in: 1...10_000, step: 10)
                DisclosureGroup("Advanced") {
                    Stepper("Batch size: \(draft.batchSize)", value: $draft.batchSize, in: 1...64)
                    Picker("Learning rate", selection: $draft.learningRate) {
                        ForEach([1e-5, 5e-5, 1e-4, 2e-4, 5e-4], id: \.self) { Text($0.formatted(.number.notation(.scientific))).tag($0) }
                    }
                    Picker("LoRA rank", selection: $draft.rank) {
                        ForEach([8, 16, 32, 64], id: \.self) { Text("\($0)").tag($0) }
                    }
                }
            }
            if let problem {
                Label(problem, systemImage: "exclamationmark.triangle").foregroundStyle(.red)
            }
            HStack {
                if let missing { Text(missing).font(.callout).foregroundStyle(.secondary) }
                Spacer()
                Button("Train", action: train).keyboardShortcut(.defaultAction).disabled(missing != nil)
            }
        }
        .formStyle(.grouped)
        .sheet(isPresented: $addingHost) { AddHostSheet(hosts: hosts) }
        .fileImporter(isPresented: $choosingFile,
                      allowedContentTypes: [UTType(filenameExtension: "jsonl") ?? .data, .json, .plainText]) { result in
            if case .success(let url) = result { draft.choose(url) }
        }
        .task(id: checkKey) { await runCheck() }
        .task(id: hosts.linkedCount) {
            // Same 15 s poll as Hosts, so a host that frees up appears without leaving the form.
            jobs.reload()
            while !Task.isCancelled {
                if !hosts.hosts.isEmpty { await hosts.refresh() }
                try? await Task.sleep(for: .seconds(15))
            }
        }
    }

    @ViewBuilder private var hostSection: some View {
        Section("Host") {
            if hosts.hosts.isEmpty {
                HStack(alignment: .firstTextBaseline) {
                    Text("Pair with a friend's Mac first.").foregroundStyle(.secondary)
                    Spacer()
                    Button("Add host…") { addingHost = true }
                }
            } else {
                if hosts.availableHosts.isEmpty {
                    LabeledContent("None of your hosts can take a job right now.") {
                        Button("Add host…") { addingHost = true }
                    }
                } else {
                    Picker("Train on", selection: $draft.hostID) {
                        ForEach(hosts.availableHosts) { h in Text(hostLabel(h)).tag(UUID?.some(h.id)) }
                    }
                }
                ForEach(hosts.hosts.filter { h in !hosts.availableHosts.contains(h) }) { h in
                    VStack(alignment: .leading, spacing: 4) {
                        LabeledContent(h.displayName, value: (hosts.status(of: h.id) ?? .checking).label)
                            .foregroundStyle(.secondary)
                        if hosts.status(of: h.id)?.isBusy == true, let job = jobs.unfinishedJob(on: h.endpointID) {
                            UnfinishedJobNote(job: job) { state.open(job: $0) }
                        }
                    }
                }
            }
        }
        // Here rather than in the poll, so a host added from this page is picked right away.
        .onChange(of: hosts.availableHosts, initial: true) { _, available in
            if !available.contains(where: { $0.id == draft.hostID }) { draft.hostID = available.first?.id }
        }
    }

    private var hostInfo: HostInfo? {
        guard let hostID = draft.hostID, case .online(let info) = hosts.status(of: hostID) else { return nil }
        return info
    }

    private var checkKey: String { "\(draft.choice)|\(draft.baseModel)" }

    /// Why Train is off, in the order the form asks; nil when everything's there.
    private var missing: String? {
        if jobs.current != nil { return "Your other fine-tune is still running." }
        if draft.hostID == nil { return hosts.hosts.isEmpty ? "Add a host to start." : "No host can take a job right now." }
        if draft.baseModel.isEmpty { return "Choose a base model." }
        if draft.dataset == nil { return "Choose a dataset." }
        guard case .ok = draft.check else { return checking ? "Checking the dataset…" : "The dataset has a problem." }
        return nil
    }

    private func hostLabel(_ h: SavedHost) -> String {
        guard case .online(let i) = hosts.status(of: h.id) else { return h.displayName }
        let specs = "\(i.chip), \(Int(i.memoryGB.rounded())) GB"
        return h.displayName.hasPrefix(specs) ? h.displayName : "\(h.displayName) · \(specs)"
    }

    private func runCheck() async {
        checking = false  // a check this one replaced may have left it on
        guard let dataset = draft.dataset, !draft.baseModel.isEmpty else { return draft.check = nil }
        let version = DatasetVersion(file: dataset, baseModel: draft.baseModel)
        guard DatasetVersion.needsCheck(version, last: draft.checkedFor, result: draft.check) else { return }
        draft.check = nil
        checking = true
        let result = await jobs.check(dataset: dataset, baseModel: draft.baseModel)
        guard !Task.isCancelled else { return }  // a newer check is running
        draft.check = result
        draft.checkedFor = version
        checking = false
    }

    private func train() {
        problem = nil
        guard let hostID = draft.hostID, let connection = hosts.connection(to: hostID), let dataset = draft.dataset,
              let host = hosts.hosts.first(where: { $0.id == hostID }) else {
            problem = "Can't connect to that host right now. See Hosts for why."
            return
        }
        do {
            let request = JobRequest(host: connection, hostName: host.displayName, baseModel: draft.baseModel, dataset: dataset,
                                     steps: draft.steps, batchSize: draft.batchSize,
                                     learningRate: draft.learningRate, rank: draft.rank)
            if let job = try jobs.start(request) { state.open(job: job.id) } else { problem = "A job is already running." }
        } catch {
            problem = "Couldn't start the job: \(error.localizedDescription)"
        }
    }
}
