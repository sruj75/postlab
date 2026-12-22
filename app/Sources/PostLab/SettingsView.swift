import AppKit
import PostLabCore
import SwiftUI

/// Settings: the mode switch, Host settings and the Self-test (SPEC-app-shell, SPEC-app-host).
struct SettingsView: View {
    let state: AppState
    @Environment(\.openWindow) private var openWindow
    @AppStorage(HostSettings.Key.cap) private var capPercent = 75
    @AppStorage(HostSettings.Key.onlyOnPower) private var onlyOnPower = true
    @AppStorage(HostSettings.Key.allowLAN) private var allowLAN = false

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
            if state.mode == .host {
                hostSection
            }
            Section("Self-test") {
                Button("Run Self-test…") {
                    openWindow(id: WindowID.selfTest)
                    WindowFront.bring("Self-test")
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

    private var hostSection: some View {
        Section("Hosting") {
            VStack(alignment: .leading) {
                Slider(value: Binding(get: { Double(capPercent) }, set: { capPercent = Int($0) }),
                       in: Double(HostSettings.capRange.lowerBound)...Double(HostSettings.capRange.upperBound),
                       step: 5) {
                    Text("Memory for jobs")
                }
                // Applied once the value rests for a second, however it was changed (mouse,
                // keyboard or VoiceOver), so dragging doesn't restart the engine each step.
                .task(id: capPercent) {
                    try? await Task.sleep(for: .seconds(1))
                    if !Task.isCancelled { state.host.applySettings() }
                }
                Text("\(capPercent)% of this Mac's \(Int(ThisMac.memoryGB.rounded())) GB: models that need "
                     + "more than \((ThisMac.memoryGB * Double(capPercent) / 100).formatted(.number.precision(.fractionLength(1)))) GB are refused.")
                    .font(.callout).foregroundStyle(.secondary)
            }
            VStack(alignment: .leading, spacing: 4) {
                Toggle("Only on power adapter", isOn: $onlyOnPower)
                    .onChange(of: onlyOnPower) { state.host.applySettings() }
                if !onlyOnPower {
                    Text("On battery, a job stops at \(HostModel.stopAtPercent)% and new ones start "
                         + "again from \(HostModel.startFromPercent)%.")
                        .font(.callout).foregroundStyle(.secondary)
                }
            }
            VStack(alignment: .leading, spacing: 4) {
                Toggle("Allow LAN", isOn: $allowLAN)
                    .onChange(of: allowLAN) { state.host.applySettings() }
                Label("Renters on your local network can connect without Tailscale, but the key "
                      + "travels unencrypted: anyone on the network could read it and use this Mac.",
                      systemImage: "exclamationmark.triangle")
                    .font(.callout).foregroundStyle(allowLAN ? .orange : .secondary)
            }
            if state.host.settingsPending {
                Text("Changes apply when the current job ends.").font(.callout).foregroundStyle(.secondary)
            }
        }
    }
}
