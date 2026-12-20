import Charts
import PostLabCore
import SwiftUI

/// Self-test screen: wires up autorun, the saved report and the snapshot hook around the content.
struct SelfTestView: View {
    let model: SelfTestModel
    @State private var steps = Int(AppEnvironment.env["POSTLAB_SELFTEST_AUTORUN"] ?? "") ?? 50
    @State private var reportURL: URL?

    var body: some View {
        SelfTestContent(model: model, steps: $steps, reportURL: reportURL)
            .task {
                if AppEnvironment.autorunPending {
                    AppEnvironment.autorunPending = false
                    model.start(steps: steps)
                }
            }
            .onChange(of: model.isRunning) { wasRunning, running in
                if wasRunning && !running { finished() }
            }
    }

    private func finished() {
        reportURL = try? SelfTestReport(model: model, steps: steps).save(in: AppPaths.support)
        if let path = AppEnvironment.env["POSTLAB_SELFTEST_SNAPSHOT"] { snapshot(to: path) }
    }

    /// Dev hook: render the content (never this wrapper, whose .task would fire again) to a PNG.
    private func snapshot(to path: String) {
        let content = SelfTestContent(model: model, steps: .constant(steps), reportURL: reportURL)
            .frame(width: 760, height: 560).background(.white)
        let renderer = ImageRenderer(content: content)
        renderer.scale = 2
        guard let image = renderer.nsImage, let tiff = image.tiffRepresentation,
              let png = NSBitmapImageRep(data: tiff)?.representation(using: .png, properties: [:])
        else { return }
        try? png.write(to: URL(fileURLWithPath: path))
    }
}

/// What the Self-test shows. No side effects, so it can be rendered to an image safely.
struct SelfTestContent: View {
    let model: SelfTestModel
    @Binding var steps: Int
    let reportURL: URL?

    var body: some View {
        VStack(alignment: .leading, spacing: 16) {
            header
            controls
            chart
            summary
            Spacer(minLength: 0)
        }
        .padding(24)
    }

    private var header: some View {
        VStack(alignment: .leading, spacing: 4) {
            Text("Self-test").font(.largeTitle.bold())
            Text("Trains the pirate dataset on this Mac, with Host and Rent talking over localhost.")
                .foregroundStyle(.secondary)
        }
    }

    private var controls: some View {
        HStack(spacing: 16) {
            Stepper("Steps: \(steps)", value: $steps, in: 5...200, step: 5)
                .disabled(model.isRunning)
                .fixedSize()
            if model.isRunning {
                Button("Cancel", role: .cancel) { model.cancel() }
            } else {
                Button("Run Self-test") { model.start(steps: steps) }
                    .keyboardShortcut(.defaultAction)
            }
            phaseLabel
        }
    }

    @ViewBuilder private var phaseLabel: some View {
        switch model.phase {
        case .idle: Text("Ready").foregroundStyle(.secondary)
        case .startingEngine: Label("Starting the engine and loading the model…", systemImage: "hourglass")
        case .training:
            Label("Training: step \(model.points.last?.step ?? 0) of \(steps)", systemImage: "bolt.fill")
        case .finished: Label("Done", systemImage: "checkmark.circle.fill").foregroundStyle(.green)
        case .failed(let why):
            Label(why, systemImage: "xmark.octagon.fill").foregroundStyle(.red).lineLimit(3)
                .textSelection(.enabled)
        }
    }

    private var chart: some View {
        Chart(model.points) { point in
            LineMark(x: .value("Step", point.step), y: .value("Loss", point.loss))
                .interpolationMethod(.monotone)
            PointMark(x: .value("Step", point.step), y: .value("Loss", point.loss))
                .symbolSize(18)
        }
        .chartXAxisLabel("Step")
        .chartYAxisLabel("Training loss")
        .chartXScale(domain: 1...max(steps, 2))
        .frame(minHeight: 260)
        .overlay {
            if model.points.isEmpty {
                Text(model.isRunning ? "Waiting for the first step…" : "Loss appears here as it trains.")
                    .foregroundStyle(.secondary)
            }
        }
    }

    @ViewBuilder private var summary: some View {
        if let done = model.done {
            let drop = (1 - done.finalLoss / done.firstLoss) * 100
            Text(String(format: "Loss %.2f → %.2f (%.0f%% lower)", done.firstLoss, done.finalLoss, drop))
                .font(.title3.monospacedDigit())
        }
        if let reportURL {
            Text("Report saved: \(reportURL.path)").font(.caption).foregroundStyle(.secondary)
                .textSelection(.enabled)
        }
    }
}
