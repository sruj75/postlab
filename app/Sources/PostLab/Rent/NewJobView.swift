import PostLabCore
import SwiftUI
import UniformTypeIdentifiers

/// New fine-tune (SPEC-app-rent): host, base model, dataset, steps, and Advanced.
struct NewJobView: View {
    let hosts: HostsModel
    let jobs: JobsModel
    let started: (String) -> Void

    @State private var hostID: UUID?
    @State private var baseModel = ModelSuggestion.all[0].id
    @State private var dataset: URL?
    @State private var check: DatasetCheck?
    @State private var checking = false
    @State private var steps = 100
    @State private var batchSize = 4
    @State private var learningRate = 1e-4
    @State private var rank = 32
    @State private var choosingFile = false
    @State private var problem: String?

    var body: some View {
        Form {
            Section {
                Picker("Host", selection: $hostID) {
                    Text(hosts.availableHosts.isEmpty ? "No host available" : "Choose a host").tag(UUID?.none)
                    ForEach(hosts.availableHosts) { h in Text(hostLabel(h)).tag(UUID?.some(h.id)) }
                }
                if hosts.availableHosts.isEmpty {
                    Text("Only hosts that are online, free and taking jobs are listed. See Hosts.")
                        .font(.callout).foregroundStyle(.secondary)
                }
            }
            Section("Base model") {
                TextField("Model", text: $baseModel, prompt: Text("mlx-community/…"))
                ForEach(ModelSuggestion.all) { m in
                    let fits = hostInfo.map(m.fits) ?? true
                    Button {
                        baseModel = m.id
                    } label: {
                        HStack {
                            Image(systemName: baseModel == m.id ? "checkmark.circle.fill" : "circle")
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
                    .accessibilityLabel("\(m.shortName), needs \(m.approxLabel)\(fits ? "" : ", too big for this host")")
                }
            }
            Section("Dataset") {
                HStack {
                    Text(dataset?.lastPathComponent ?? "No file chosen").foregroundStyle(dataset == nil ? .secondary : .primary)
                    Spacer()
                    Button("Choose…") { choosingFile = true }
                }
                if checking {
                    ProgressView().controlSize(.small)
                } else if let check {
                    switch check {
                    case .ok: Label(check.summary, systemImage: "checkmark.circle").foregroundStyle(.green)
                    case .problem(let p): Label(p, systemImage: "exclamationmark.triangle").foregroundStyle(.red)
                    }
                }
                Text("A .jsonl file: one example per line, as \"messages\" or \"prompt\"/\"completion\".")
                    .font(.callout).foregroundStyle(.secondary)
            }
            Section {
                Stepper("Steps: \(steps)", value: $steps, in: 1...10_000, step: 10)
                DisclosureGroup("Advanced") {
                    Stepper("Batch size: \(batchSize)", value: $batchSize, in: 1...64)
                    Picker("Learning rate", selection: $learningRate) {
                        ForEach([1e-5, 5e-5, 1e-4, 2e-4, 5e-4], id: \.self) { Text($0.formatted(.number.notation(.scientific))).tag($0) }
                    }
                    Picker("LoRA rank", selection: $rank) {
                        ForEach([8, 16, 32, 64], id: \.self) { Text("\($0)").tag($0) }
                    }
                }
            }
            if let problem {
                Label(problem, systemImage: "exclamationmark.triangle").foregroundStyle(.red)
            }
            HStack {
                Spacer()
                Button("Train", action: train).keyboardShortcut(.defaultAction).disabled(!canTrain)
            }
        }
        .formStyle(.grouped)
        .navigationTitle("New fine-tune")
        .fileImporter(isPresented: $choosingFile,
                      allowedContentTypes: [UTType(filenameExtension: "jsonl") ?? .data, .json, .plainText]) { result in
            if case .success(let url) = result { dataset = url }
        }
        .task(id: "\(dataset?.path ?? "")|\(baseModel)") { await runCheck() }
        .task {
            // Same 15 s poll as Hosts, so a host that frees up appears without leaving the form.
            while !Task.isCancelled {
                if !hosts.hosts.isEmpty { await hosts.refresh() }
                let available = hosts.availableHosts.map(\.id)
                if hostID.map({ !available.contains($0) }) ?? true { hostID = available.first }
                try? await Task.sleep(for: .seconds(15))
            }
        }
    }

    private var hostInfo: HostInfo? {
        guard let hostID, case .online(let info) = hosts.status(of: hostID) else { return nil }
        return info
    }

    private var canTrain: Bool {
        guard hostID != nil, dataset != nil, case .ok = check, !baseModel.isEmpty, jobs.current == nil else { return false }
        return true
    }

    private func hostLabel(_ h: SavedHost) -> String {
        guard case .online(let i) = hosts.status(of: h.id) else { return h.address }
        return "\(h.address) · \(i.chip), \(Int(i.memoryGB.rounded())) GB"
    }

    private func runCheck() async {
        check = nil
        guard let dataset, !baseModel.isEmpty else { return }
        checking = true
        let result = await jobs.check(dataset: dataset, baseModel: baseModel)
        if !Task.isCancelled { check = result }
        checking = false
    }

    private func train() {
        problem = nil
        guard let hostID, let code = hosts.code(for: hostID), let dataset,
              let host = hosts.hosts.first(where: { $0.id == hostID }) else {
            problem = "That host has no key any more. Pair with it again in Hosts."
            return
        }
        do {
            let request = JobRequest(host: code, hostName: host.address, baseModel: baseModel, dataset: dataset,
                                     steps: steps, batchSize: batchSize, learningRate: learningRate, rank: rank)
            if let job = try jobs.start(request) { started(job.id) } else { problem = "A job is already running." }
        } catch {
            problem = "Couldn't start the job: \(error.localizedDescription)"
        }
    }
}
