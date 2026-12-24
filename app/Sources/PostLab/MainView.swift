import PostLabCore
import SwiftUI

extension AppSection {
    var title: String {
        switch self {
        case .newJob: "New fine-tune"
        case .jobs: "Jobs"
        case .hosts: "Hosts"
        case .share: "Share this Mac"
        case .selfTest: "Self-test"
        }
    }

    var symbol: String {
        switch self {
        case .newJob: "plus.circle"
        case .jobs: "list.bullet.rectangle"
        case .hosts: "network"
        case .share: "desktopcomputer"
        case .selfTest: "checkmark.seal"
        }
    }
}

/// The window's content: the first question, setup, then the pages (SPEC-app-window).
struct RootView: View {
    let state: AppState

    var body: some View {
        content.task(id: state.screen) {
            if AppEnvironment.autorunPending, state.screen == .home { state.section = .selfTest }
        }
    }

    @ViewBuilder private var content: some View {
        if case .failure(let why) = state.setup {
            BrokenAppView(reason: why.reason)
        } else {
            switch state.screen {
            case .welcome:
                WelcomeView { section in
                    state.section = section
                    state.started = true
                }
            case .setup:
                if case .success(let model) = state.setup {
                    RuntimeSetupView(model: model).task { model.start() }
                }
            case .home:
                MainView(state: state)
            }
        }
    }
}

/// Fine-tuning on a friend's Mac and sharing this one, side by side.
struct MainView: View {
    @Bindable var state: AppState

    var body: some View {
        NavigationSplitView {
            List(selection: Binding(get: { state.section }, set: { if let s = $0 { state.section = s } })) {
                Section("Fine-tune") {
                    row(.newJob)
                    row(.jobs, badge: state.jobs.current == nil ? nil : "Running")
                    row(.hosts)
                }
                Section("This Mac") {
                    row(.share, badge: state.host.status.badge)
                    row(.selfTest, badge: state.selfTest.isRunning ? "Running" : nil)
                }
            }
            .navigationSplitViewColumnWidth(min: 230, ideal: 240, max: 300)
        } detail: {
            page.navigationTitle(state.section.title)
        }
    }

    /// The tag must be outermost, or the List can't select the row.
    private func row(_ section: AppSection, badge: String? = nil) -> some View {
        Label(section.title, systemImage: section.symbol)
            .badge(badge.map { Text($0) })
            .tag(section)
    }

    @ViewBuilder private var page: some View {
        switch state.section {
        case .newJob: NewJobView(state: state, draft: state.draft)
        case .jobs: JobsView(jobs: state.jobs, hosts: state.hosts, open: $state.openJob)
        case .hosts: HostsView(state: state)
        case .share: ShareView(state: state)
        case .selfTest: SelfTestView(state: state)
        }
    }
}

/// First launch: only picks which page opens first.
struct WelcomeView: View {
    let start: (AppSection) -> Void

    var body: some View {
        VStack(alignment: .leading, spacing: 24) {
            VStack(alignment: .leading, spacing: 8) {
                Text("Welcome to PostLab").font(.largeTitle.bold())
                Text("Fine-tune models on a friend's Mac, or lend them yours. Where do you want to start?")
                    .font(.title3).foregroundStyle(.secondary)
                    .fixedSize(horizontal: false, vertical: true)
            }
            VStack(alignment: .leading, spacing: 12) {
                choice("Fine-tune on a friend's Mac", "Send a job, get the trained adapter back.",
                       symbol: "network", section: .hosts)
                choice("Share this Mac", "Let a friend run fine-tune jobs on it while you're not using it.",
                       symbol: "desktopcomputer", section: .share)
            }
            Text("You can do both at any time. First, PostLab downloads what it needs (about 400 MB, once).")
                .font(.callout).foregroundStyle(.secondary)
            Spacer(minLength: 0)
        }
        .frame(maxWidth: 520, alignment: .leading)
        .padding(32)
        .frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .top)
    }

    private func choice(_ title: String, _ blurb: String, symbol: String, section: AppSection) -> some View {
        Button { start(section) } label: {
            HStack(spacing: 12) {
                Image(systemName: symbol).font(.title2).frame(width: 32).accessibilityHidden(true)
                VStack(alignment: .leading, spacing: 2) {
                    Text(title).font(.headline)
                    Text(blurb).font(.callout).foregroundStyle(.secondary)
                }
                Spacer()
                Image(systemName: "chevron.forward").foregroundStyle(.secondary).accessibilityHidden(true)
            }
            .padding(8)
            .frame(maxWidth: .infinity, alignment: .leading)
        }
        .controlSize(.large)
    }
}
