import AppKit
import Charts
import PostLabCore
import SwiftUI

/// Jobs: the running one and past ones read back from their folders (SPEC-app-rent).
struct JobsView: View {
    let jobs: JobsModel
    let hosts: HostsModel
    @Binding var open: String?
    @State private var deleting: JobSummary?
    @State private var path: [String] = []

    var body: some View {
        NavigationStack(path: $path) {
            Group {
                if jobs.past.isEmpty && jobs.current == nil {
                    ContentUnavailableView("No jobs yet", systemImage: "list.bullet.rectangle",
                                           description: Text("Start one from New fine-tune."))
                } else {
                    List {
                        ForEach(jobs.past) { job in
                            NavigationLink(value: job.id) { JobRow(job: job) }
                                .contextMenu {
                                    Button("Show in Finder") { NSWorkspace.shared.activateFileViewerSelecting([job.folder]) }
                                    Button("Delete…", role: .destructive) { deleting = job }
                                        .disabled(job.status == "Running")
                                }
                        }
                    }
                }
            }
            .navigationDestination(for: String.self) { id in
                JobDetail(jobs: jobs, hosts: hosts, id: id)
            }
        }
        // `open` (set by Train) is pushed onto the path; an initially-true
        // navigationDestination(isPresented:) didn't always push on macOS.
        .onAppear {
            jobs.reload()
            showRequestedJob()
        }
        .onChange(of: open) { showRequestedJob() }
        .confirmationDialog("Delete this job's folder?", isPresented: Binding(
            get: { deleting != nil }, set: { if !$0 { deleting = nil } }), presenting: deleting) { job in
            Button("Delete", role: .destructive) { try? jobs.delete(job.id) }
        } message: { job in
            Text("The adapter and the progress log on this Mac are removed."
                 + (job.dataOnHost ? " Its data on \(job.hostName) stays for up to 24 hours: finish the job first to delete it now." : ""))
        }
    }
}

extension JobsView {
    fileprivate func showRequestedJob() {
        guard let id = open else { return }
        path = [id]
        open = nil
    }
}

struct JobRow: View {
    let job: JobSummary

    var body: some View {
        HStack {
            VStack(alignment: .leading, spacing: 2) {
                Text(job.baseModel.split(separator: "/").last.map(String.init) ?? job.baseModel).font(.headline)
                Text("\(job.createdAt.formatted(date: .abbreviated, time: .shortened)) · \(job.hostName)")
                    .font(.callout).foregroundStyle(.secondary)
                if job.dataOnHost {
                    Label("Not finished: its data is still on the host", systemImage: "hourglass").font(.callout)
                }
            }
            Spacer()
            if let loss = job.finalLoss {
                Text("loss \(loss.formatted(.number.precision(.fractionLength(2))))").monospacedDigit()
                    .foregroundStyle(.secondary)
            }
            Text(job.status)
        }
        .accessibilityElement(children: .combine)
    }
}

/// The live job when it's the running one, otherwise a replay of its progress.jsonl.
struct JobDetail: View {
    let jobs: JobsModel
    let hosts: HostsModel
    let id: String

    var body: some View {
        let folder = jobs.jobsDirectory.appendingPathComponent(id)
        if let current = jobs.current, current.id == id {
            JobView(job: current, folder: folder, jobs: jobs, hosts: hosts) { jobs.cancel() }
        } else if let job = try? JobModel.replay(progress: folder.appendingPathComponent("progress.jsonl")) {
            JobView(job: job, folder: folder, jobs: jobs, hosts: hosts, cancel: nil)
        } else {
            ContentUnavailableView("Job not found", systemImage: "questionmark.folder")
        }
    }
}

struct JobView: View {
    let job: JobModel
    let folder: URL
    let jobs: JobsModel
    let hosts: HostsModel
    let cancel: (() -> Void)?
    @State private var showLog = false
    @State private var saved: String?
    @State private var saveProblem: String?

    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 16) {
                header
                if let downloaded = job.downloaded {
                    VStack(alignment: .leading, spacing: 4) {
                        ProgressView(value: downloaded).accessibilityLabel("Adapter download")
                        if throughRelay {
                            Text("This goes through a relay, because the two Macs couldn't connect directly. "
                                 + "It can take 20 minutes or more.")
                                .font(.callout).foregroundStyle(.secondary)
                        }
                    }
                }
                if let from = job.resumedFrom {
                    Label("The host restarted; resumed from step \(from).", systemImage: "arrow.clockwise")
                        .padding(8).frame(maxWidth: .infinity, alignment: .leading)
                        .background(.yellow.opacity(0.15), in: RoundedRectangle(cornerRadius: 6))
                }
                if let failure = job.failureText, case .failed(let code, _) = job.phase {
                    VStack(alignment: .leading, spacing: 2) {
                        Label(failure, systemImage: "exclamationmark.triangle").foregroundStyle(.red)
                        Text(code).font(.caption.monospaced()).foregroundStyle(.secondary)
                    }
                }
                chart
                if job.phase == .done {
                    result
                    if let done = job.done { HostDataSection(jobs: jobs, hosts: hosts, id: job.id, done: done) }
                    comparison
                }
                DisclosureGroup("Log", isExpanded: $showLog) {
                    Text(logTail).font(.caption.monospaced()).textSelection(.enabled)
                        .frame(maxWidth: .infinity, alignment: .leading)
                }
            }
            .padding(20)
        }
        .navigationTitle(title)
        .navigationSubtitle(subtitle)
        .toolbar {
            if let cancel, job.isRunning {
                Button(job.cancelling ? "Cancelling…" : "Cancel", role: .destructive, action: cancel)
                    .disabled(job.cancelling)
                    .help("Stop this job and free the host")
            }
        }
    }

    private var throughRelay: Bool {
        jobs.meta(for: job.id)?.hostID.flatMap(hosts.host(withEndpointID:)).map { hosts.path(to: $0.id) == .relay } ?? false
    }

    private var title: String {
        jobs.meta(for: job.id).map { $0.baseModel.split(separator: "/").last.map(String.init) ?? $0.baseModel } ?? job.id
    }

    private var subtitle: String {
        jobs.meta(for: job.id).map { "\($0.createdAt.formatted(date: .abbreviated, time: .shortened)) · \($0.hostName)" } ?? ""
    }

    private var header: some View {
        HStack(alignment: .firstTextBaseline, spacing: 18) {
            Text(job.progressText).font(.title2.bold()).monospacedDigit()
            if let tps = job.tokensPerSecond { Text("\(Int(tps)) tokens/s").monospacedDigit() }
            if let eta = job.eta, !job.cancelling { Text("about \(Duration.seconds(eta).formatted(.units(allowed: [.hours, .minutes, .seconds], width: .abbreviated))) left") }
            Spacer()
            Text(job.cancelling && job.isRunning ? "Cancelling…" : JobsModelStatus.text(job.phase))
                .foregroundStyle(.secondary)
        }
    }

    private var chart: some View {
        Chart {
            ForEach(job.points) { p in
                LineMark(x: .value("Step", p.step), y: .value("Loss", p.loss))
            }
            ForEach(job.checkpoints, id: \.self) { s in
                RuleMark(x: .value("Checkpoint", s))
                    .foregroundStyle(.secondary.opacity(0.5))
                    .lineStyle(StrokeStyle(lineWidth: 1, dash: [3, 3]))
            }
        }
        .chartXScale(domain: 0...max(job.totalSteps ?? 1, job.currentStep, 1))
        .chartXAxisLabel("Step")
        .chartYAxisLabel("Loss")
        .frame(height: 260)
        .accessibilityLabel("Loss chart")
        .accessibilityValue(job.points.last.map { "Step \($0.step), loss \($0.loss.formatted(.number.precision(.fractionLength(2))))" } ?? "No steps yet")
    }

    private var result: some View {
        VStack(alignment: .leading, spacing: 8) {
            if let d = job.done {
                Text("Loss \(d.firstLoss.formatted(.number.precision(.fractionLength(2)))) → \(d.finalLoss.formatted(.number.precision(.fractionLength(2))))")
                    .font(.headline)
            }
            if let dir = job.adapterDir {
                HStack {
                    Button("Save adapter…", action: saveAdapter)
                    Button("Show in Finder") {
                        let url = dir.path.hasPrefix("/") ? dir : folder.appendingPathComponent("adapter")
                        NSWorkspace.shared.activateFileViewerSelecting([url])
                    }
                    if let saved { Label("Saved to \(saved)", systemImage: "checkmark").foregroundStyle(.secondary) }
                }
            }
            if let saveProblem {
                Label(saveProblem, systemImage: "exclamationmark.triangle").foregroundStyle(.red)
            }
        }
    }

    /// A copy, so nobody has to drag the adapter out of PostLab's own storage.
    private func saveAdapter() {
        let panel = NSSavePanel()
        panel.title = "Save adapter"
        panel.message = "Saves a folder with the adapter's two files."
        panel.nameFieldStringValue = "\(job.id)-adapter"
        guard panel.runModal() == .OK, let url = panel.url else { return }
        do {
            try jobs.saveAdapter(of: job.id, to: url)
            saved = url.lastPathComponent
            saveProblem = nil
        } catch {
            saved = nil
            saveProblem = "Couldn't save the adapter: \(error.localizedDescription)"
        }
    }

    @ViewBuilder private var comparison: some View {
        VStack(alignment: .leading, spacing: 8) {
            if !job.compares.isEmpty {
                Grid(alignment: .topLeading, horizontalSpacing: 12, verticalSpacing: 8) {
                    GridRow {
                        Text("Prompt").bold()
                        Text("Original").bold()
                        Text("Fine-tuned").bold()
                    }
                    ForEach(Array(job.compares.enumerated()), id: \.offset) { _, c in
                        GridRow {
                            Text(c.prompt)
                            Text(ModelText.attributed(c.base)).foregroundStyle(.secondary)
                            Text(ModelText.attributed(c.finetuned))
                        }
                    }
                }
                .textSelection(.enabled)
            }
        }
    }

    /// The recipe's own log lines (stderr), last 40 of today's file.
    private var logTail: String {
        let text = (try? String(contentsOf: AppPaths.log(for: "postlab.recipes.sl_basic"), encoding: .utf8)) ?? ""
        return text.split(separator: "\n", omittingEmptySubsequences: false).suffix(40).joined(separator: "\n")
    }
}

enum JobsModelStatus {
    static func text(_ phase: JobModel.Phase) -> String {
        switch phase {
        case .starting: "Starting…"
        case .running: "Training"
        case .done: "Done"
        case .failed: "Failed"
        case .cancelled: "Cancelled"
        case .stopped: "Stopped"
        }
    }
}
