import AppKit
import PostLabCore
import SwiftUI

/// Settings: the mode switch and the Self-test (SPEC-app-shell).
struct SettingsView: View {
    let state: AppState
    @Environment(\.openWindow) private var openWindow

    var body: some View {
        Form {
            Section {
                Picker("Use this Mac to", selection: Binding(
                    get: { state.mode ?? .rent }, set: { state.mode = $0 }
                )) {
                    ForEach(AppMode.allCases, id: \.self) { Text($0.title).tag($0) }
                }
                .pickerStyle(.radioGroup)
                Text(state.mode == .host
                     ? "Host mode: menu bar only, no Dock icon."
                     : "Rent mode: a regular app with a Dock icon and a dashboard.")
                    .font(.callout).foregroundStyle(.secondary)
            }
            Section("Self-test") {
                Button("Run Self-test…") {
                    openWindow(id: WindowID.selfTest)
                    NSApp.activate(ignoringOtherApps: true)
                }
                .disabled(!state.runtimeReady)
                if let report = state.lastReport {
                    Text("Last report: \(report.lastPathComponent)").font(.caption)
                        .foregroundStyle(.secondary).textSelection(.enabled)
                }
            }
        }
        .formStyle(.grouped)
        .frame(width: 460)
        .fixedSize(horizontal: false, vertical: true)
    }
}
