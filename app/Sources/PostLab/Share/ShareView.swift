import PostLabCore
import SwiftUI

/// Everything about lending this Mac, on one page (SPEC-app-window): the switch, the current
/// job, connecting a friend, limits, and this Mac.
struct ShareView: View {
    @Bindable var state: AppState
    private var host: HostModel { state.host }

    var body: some View {
        Form {
            SharingSection(state: state)
            if let job = host.job { CurrentJobSection(job: job) { state.confirmingStopJob = true } }
            ConnectSection(host: host)
            LimitsSection(host: host)
            ThisMacSection(state: state)
        }
        .formStyle(.grouped)
        .task {
            while !Task.isCancelled {
                host.checkNetwork()
                try? await Task.sleep(for: .seconds(5))
            }
        }
        .confirmationDialog("Stop sharing this Mac?", isPresented: $state.confirmingStopSharing) {
            Button("Stop sharing", role: .destructive) { host.setAvailable(false) }
        } message: {
            Text("Your friend's job is still open. It ends, and they'll see that you stopped it.")
        }
        .confirmationDialog("Stop your friend's job?", isPresented: $state.confirmingStopJob) {
            Button("Stop job", role: .destructive) { Task { await host.stopJob() } }
        } message: {
            Text("They'll see that you stopped it. This Mac stays shared and can take another job.")
        }
    }
}

/// The state in words, what it means, and the one switch.
private struct SharingSection: View {
    let state: AppState
    private var host: HostModel { state.host }

    var body: some View {
        Section {
            // The state is the switch's label: with a hidden label, macOS gave Accessibility no
            // way to press it.
            Toggle(isOn: Binding(get: { host.isAvailable }, set: { state.setSharing($0) })) {
                HStack(spacing: 12) {
                    Image(systemName: StatusIcon.symbol(host.status))
                        .font(.title).foregroundStyle(tint).frame(width: 36)
                        .accessibilityHidden(true)
                    VStack(alignment: .leading, spacing: 2) {
                        Text(host.status.title).font(.title2.bold())
                        Text(host.status.detail).foregroundStyle(.secondary)
                            .fixedSize(horizontal: false, vertical: true)
                    }
                }
            }
            .toggleStyle(.switch).controlSize(.large)
            .accessibilityLabel("Share this Mac. \(host.status.title). \(host.status.detail)")
            .padding(.vertical, 4)
            if host.showLidNotice {
                HStack(alignment: .firstTextBaseline) {
                    Label("Keep the lid open, or use an external display. Closing the lid puts this Mac "
                          + "to sleep, even during a job.", systemImage: "laptopcomputer")
                    Spacer()
                    Button("Got it") { host.dismissLidNotice() }
                }
            }
            if let notice = host.notice {
                Label(notice, systemImage: "exclamationmark.triangle").foregroundStyle(.red)
            }
        }
    }

    private var tint: Color {
        switch host.status {
        case .off, .starting: .secondary
        case .available, .training: .green
        case .paused, .lowBattery: .orange
        case .error: .red
        }
    }
}

private struct CurrentJobSection: View {
    let job: HostModel.Job
    let stop: () -> Void

    var body: some View {
        Section("Current job") {
            LabeledContent("Model", value: job.baseModel.split(separator: "/").last.map(String.init) ?? job.baseModel)
            LabeledContent("Steps done") { Text(job.step.formatted()).monospacedDigit() }
            LabeledContent(job.step == 0 ? "Started" : "Last step") {
                Text("\(job.lastActivity, style: .relative) ago").monospacedDigit()
            }
            LabeledContent("Memory in use",
                           value: "\(job.memoryGB.formatted(.number.precision(.fractionLength(1)))) GB")
            HStack(alignment: .firstTextBaseline) {
                Text("No new steps for a while? The job is probably done, and your friend still needs to "
                     + "finish it in PostLab. If they don't, this Mac is freed after 30 minutes.")
                    .font(.callout).foregroundStyle(.secondary)
                    .fixedSize(horizontal: false, vertical: true)
                Spacer(minLength: 16)
                Button("Stop job…", role: .destructive, action: stop)
            }
        }
    }
}

private struct LimitsSection: View {
    let host: HostModel
    @AppStorage(HostSettings.Key.cap) private var capPercent = 75
    @AppStorage(HostSettings.Key.onlyOnPower) private var onlyOnPower = true

    var body: some View {
        Section("Limits") {
            VStack(alignment: .leading, spacing: 4) {
                Slider(value: Binding(get: { Double(capPercent) }, set: { capPercent = Int($0) }),
                       in: Double(HostSettings.capRange.lowerBound)...Double(HostSettings.capRange.upperBound),
                       step: 5) { Text("Memory for jobs") }
                    // Applied once the value rests for a second, however it was changed (mouse,
                    // keyboard or VoiceOver), so dragging doesn't restart the engine each step.
                    .task(id: capPercent) {
                        try? await Task.sleep(for: .seconds(1))
                        if !Task.isCancelled { host.applySettings() }
                    }
                    .onDisappear { host.applySettings() }  // left the page within that second
                Text("Up to \(capGB) GB of this Mac's \(Int(ThisMac.memoryGB.rounded())) GB. Bigger models are refused.")
                    .font(.callout).foregroundStyle(.secondary)
            }
            VStack(alignment: .leading, spacing: 4) {
                Toggle("Only on power adapter", isOn: $onlyOnPower)
                    .onChange(of: onlyOnPower) { host.applySettings() }
                Text(onlyOnPower
                     ? "Unplugging this Mac stops a running job and pauses new ones."
                     : "On battery, a job stops at \(HostModel.stopAtPercent)% and new ones start again "
                         + "from \(HostModel.startFromPercent)%.")
                    .font(.callout).foregroundStyle(.secondary)
            }
            if host.settingsPending {
                Label("Changes apply when the current job ends.", systemImage: "clock")
                    .font(.callout).foregroundStyle(.secondary)
            }
        }
    }

    private var capGB: String {
        (ThisMac.memoryGB * Double(capPercent) / 100).formatted(.number.precision(.fractionLength(1)))
    }
}

private struct ThisMacSection: View {
    let state: AppState
    @State private var lastTest: SelfTestReport.Last?

    var body: some View {
        Section("This Mac") {
            LabeledContent("Chip and memory", value: "\(ThisMac.chip), \(Int(ThisMac.memoryGB.rounded())) GB")
            LabeledContent("Power", value: power)
            LabeledContent("Self-test") {
                HStack {
                    Text(testResult).foregroundStyle(.secondary)
                    Button(lastTest == nil ? "Run…" : "Open…") { state.section = .selfTest }
                }
            }
        }
        .onAppear { lastTest = SelfTestReport.latest(in: AppPaths.support) }
    }

    private var power: String {
        let source = state.host.powerState == .battery ? "On battery" : "On power adapter"
        return state.host.batteryPercent.map { "\(source), \($0)%" } ?? source
    }

    private var testResult: String {
        guard let lastTest else { return "Not run yet. It checks that training works here." }
        return "\(lastTest.passed ? "Passed" : "Failed") \(lastTest.date.formatted(date: .abbreviated, time: .omitted))"
    }
}
