import Charts
import PostLabCore
import SwiftUI

/// Self-test window: wires up autorun, the saved report and the snapshot hook around the content.
struct SelfTestView: View {
    let state: AppState
    @State private var steps = Int(AppEnvironment.env["POSTLAB_SELFTEST_AUTORUN"] ?? "") ?? 50
    private var model: SelfTestModel { state.selfTest }

    var body: some View {
        ScrollView {
            SelfTestContent(model: model, steps: $steps, reportURL: state.lastReport)
        }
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
        state.lastReport = try? SelfTestReport(model: model, steps: steps, appVersion: AppEnvironment.appVersion)
            .save(in: AppPaths.support)
        if let path = AppEnvironment.env["POSTLAB_SELFTEST_SNAPSHOT"] { snapshot(to: path) }
    }

    /// Dev hook: render the content (never this wrapper, whose .task would fire again) to a PNG.
    private func snapshot(to path: String) {
        let content = SelfTestContent(model: model, steps: .constant(steps), reportURL: state.lastReport)
            .frame(width: 820).fixedSize(horizontal: false, vertical: true)
            .background(.white).environment(\.colorScheme, .light)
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
            if let checks = model.checks { checklist(checks) }
            if !model.answers.isEmpty { answers }
            if let reportURL {
                Text("Report saved: \(reportURL.path)").font(.caption).foregroundStyle(.secondary)
                    .textSelection(.enabled)
            }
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
            if model.points.count >= steps {
                Label("Checking the result…", systemImage: "hourglass")
            } else {
                Label("Training: step \(model.points.last?.step ?? 0) of \(steps)", systemImage: "bolt.fill")
            }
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
        .frame(height: 220)
        .overlay {
            if model.points.isEmpty {
                Text(model.isRunning ? "Waiting for the first step…" : "Loss appears here as it trains.")
                    .foregroundStyle(.secondary)
            }
        }
    }

    private func checklist(_ checks: SelfTestChecks) -> some View {
        VStack(alignment: .leading, spacing: 8) {
            Label(checks.passed ? "Self-test passed" : "Self-test failed",
                  systemImage: checks.passed ? "checkmark.seal.fill" : "xmark.seal.fill")
                .font(.title2.bold()).foregroundStyle(checks.passed ? .green : .red)
            Text("The Self-test checks that training works and the model picked up the pirate style. It doesn't check facts: a 0.5B model after 50 steps still gets some wrong.")
                .font(.callout).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
            ForEach(checks.items, id: \.title) { item in
                HStack(alignment: .firstTextBaseline, spacing: 8) {
                    Image(systemName: item.passed ? "checkmark.circle.fill" : "xmark.circle.fill")
                        .foregroundStyle(item.passed ? .green : .red)
                    Text(item.title).bold()
                    Text(item.detail).foregroundStyle(.secondary)
                }
            }
        }
    }

    private var answers: some View {
        VStack(alignment: .leading, spacing: 10) {
            Text("Base vs fine-tuned").font(.headline)
            Text("Answers stop at 64 tokens, so long ones end mid-sentence.")
                .font(.caption).foregroundStyle(.secondary)
            Grid(alignment: .topLeading, horizontalSpacing: 12, verticalSpacing: 10) {
                GridRow {
                    Text("Prompt").bold()
                    Text("Base model").bold()
                    Text("Fine-tuned").bold()
                }
                .foregroundStyle(.secondary)
                ForEach(Array(model.answers.enumerated()), id: \.offset) { _, answer in
                    GridRow {
                        Text(answer.prompt)
                        AnswerText(text: answer.base)
                        AnswerText(text: answer.finetuned)
                    }
                    .font(.callout)
                }
            }
        }
    }
}

/// One answer, flagged when it counts as pirate speak.
struct AnswerText: View {
    let text: String

    var body: some View {
        HStack(alignment: .firstTextBaseline, spacing: 4) {
            if Pirate.isPirate(text) {
                Image(systemName: "flag.fill").foregroundStyle(.orange).help("Counts as pirate speak")
            }
            Text(text).fixedSize(horizontal: false, vertical: true)
        }
        .frame(maxWidth: .infinity, alignment: .leading)
    }
}
