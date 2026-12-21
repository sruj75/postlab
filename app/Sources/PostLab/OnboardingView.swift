import PostLabCore
import SwiftUI

/// Onboarding, step 1: "What do you want to do?" (SPEC-app-shell).
struct ModeChoiceView: View {
    let choose: (AppMode) -> Void

    var body: some View {
        VStack(alignment: .leading, spacing: 20) {
            VStack(alignment: .leading, spacing: 4) {
                Text("Welcome to PostLab").font(.largeTitle.bold())
                Text("What do you want to do?").font(.title2).foregroundStyle(.secondary)
            }
            HStack(alignment: .top, spacing: 16) {
                ForEach(AppMode.allCases, id: \.self) { mode in
                    Button { choose(mode) } label: { ModeCard(mode: mode) }
                        .buttonStyle(.plain)
                        .accessibilityLabel(mode.title)
                        .accessibilityHint(mode.blurb)
                }
            }
            Text("You can change this later in Settings.").font(.callout).foregroundStyle(.secondary)
            Spacer(minLength: 0)
        }
        .padding(24)
    }
}

struct ModeCard: View {
    let mode: AppMode

    var body: some View {
        VStack(alignment: .leading, spacing: 10) {
            Image(systemName: mode == .host ? "desktopcomputer" : "sparkles")
                .font(.system(size: 30)).foregroundStyle(.tint)
            Text(mode.title).font(.title2.bold())
            Text(mode.blurb).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
            Spacer(minLength: 0)
        }
        .padding(18)
        .frame(maxWidth: .infinity, minHeight: 170, alignment: .topLeading)
        .background(.quaternary.opacity(0.4), in: RoundedRectangle(cornerRadius: 12))
        .overlay(RoundedRectangle(cornerRadius: 12).strokeBorder(.separator))
        .contentShape(RoundedRectangle(cornerRadius: 12))
    }
}

/// Onboarding, last step: setup is done; offer the Self-test.
struct OnboardingDoneView: View {
    let mode: AppMode
    let finish: (_ runSelfTest: Bool) -> Void

    var body: some View {
        VStack(alignment: .leading, spacing: 16) {
            Label("PostLab is ready", systemImage: "checkmark.seal.fill")
                .font(.largeTitle.bold()).foregroundStyle(.green)
            Text(mode == .host
                 ? "PostLab lives in the menu bar. Before lending this Mac out, run the Self-test: it trains a small model on this Mac to check everything works. It takes a few minutes, plus a one-time 300 MB model download."
                 : "Before renting, run the Self-test: it trains a small model on this Mac to check everything works. It takes a few minutes, plus a one-time 300 MB model download.")
                .fixedSize(horizontal: false, vertical: true)
            HStack {
                Button("Run Self-test") { finish(true) }.keyboardShortcut(.defaultAction)
                Button("Skip for now") { finish(false) }
            }
            Spacer(minLength: 0)
        }
        .padding(24)
    }
}

/// After onboarding. Host and Rent fill these in (app-host, app-rent).
struct HomeView: View {
    let mode: AppMode
    let runSelfTest: () -> Void

    var body: some View {
        VStack(alignment: .leading, spacing: 12) {
            Text(mode == .host ? "Host" : "Rent").font(.largeTitle.bold())
            Text(mode == .host
                 ? "PostLab runs from the menu bar. You can close this window."
                 : "Your hosts and fine-tune jobs will appear here.")
                .foregroundStyle(.secondary)
            Button("Run Self-test…", action: runSelfTest)
            Spacer(minLength: 0)
        }
        .padding(24)
    }
}
