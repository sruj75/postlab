import AppKit
import PostLabCore
import SwiftUI

/// First-launch setup screen: the three steps, live output, and on failure the step, the last
/// 50 log lines and Retry (SPEC-app-shell).
struct RuntimeSetupView: View {
    let model: RuntimeSetupModel

    var body: some View {
        VStack(alignment: .leading, spacing: 16) {
            VStack(alignment: .leading, spacing: 4) {
                Text("Setting up PostLab").font(.largeTitle.bold())
                Text("A one-time download of Python and MLX, about 400 MB. It takes a few minutes.")
                    .foregroundStyle(.secondary)
            }
            VStack(alignment: .leading, spacing: 8) {
                ForEach(Array(model.titles.enumerated()), id: \.offset) { index, title in
                    Label { Text(title) } icon: { icon(for: index) }
                }
            }
            .font(.title3)
            output
            Spacer(minLength: 0)
        }
        .padding(24)
    }

    @ViewBuilder private func icon(for index: Int) -> some View {
        switch model.phase {
        case .ready:
            Image(systemName: "checkmark.circle.fill").foregroundStyle(.green)
        case .running(let step) where index < step:
            Image(systemName: "checkmark.circle.fill").foregroundStyle(.green)
        case .running(let step) where index == step:
            ProgressView().controlSize(.small)
        case .failed(let step, _) where index < step:
            Image(systemName: "checkmark.circle.fill").foregroundStyle(.green)
        case .failed(let step, _) where index == step:
            Image(systemName: "xmark.octagon.fill").foregroundStyle(.red)
        default:
            Image(systemName: "circle").foregroundStyle(.secondary)
        }
    }

    @ViewBuilder private var output: some View {
        switch model.phase {
        case .running:
            Text(model.recentLines.suffix(6).joined(separator: "\n"))
                .font(.caption.monospaced()).foregroundStyle(.secondary).lineLimit(6)
                .frame(maxWidth: .infinity, alignment: .leading)
        case .failed(let step, let message):
            VStack(alignment: .leading, spacing: 8) {
                Text("\(model.titles[safe: step] ?? "Setup") failed: \(message)")
                    .foregroundStyle(.red).textSelection(.enabled)
                Text("This is usually the internet connection. Check you're online, then press Retry.")
                    .foregroundStyle(.secondary)
                Text("Last \(RuntimeSetupModel.keptLines) lines of the log").font(.headline)
                ScrollView {
                    Text(model.recentLines.isEmpty ? "(no output)" : model.recentLines.joined(separator: "\n"))
                        .font(.caption.monospaced()).textSelection(.enabled)
                        .frame(maxWidth: .infinity, alignment: .leading)
                }
                .frame(minHeight: 160)
                .padding(8)
                .background(.quaternary.opacity(0.5), in: RoundedRectangle(cornerRadius: 6))
                HStack {
                    Button("Retry") { model.retry() }.keyboardShortcut(.defaultAction)
                    Button("Show full log") {
                        NSWorkspace.shared.activateFileViewerSelecting([model.logURL])
                    }
                    Text(model.logURL.path).font(.caption).foregroundStyle(.secondary)
                        .textSelection(.enabled)
                }
            }
        case .idle, .ready:
            EmptyView()
        }
    }
}

extension Array {
    subscript(safe index: Int) -> Element? { indices.contains(index) ? self[index] : nil }
}
