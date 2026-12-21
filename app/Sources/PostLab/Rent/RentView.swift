import PostLabCore
import SwiftUI

/// Rent mode's dashboard (SPEC-app-rent): Hosts · New fine-tune · Jobs.
struct RentView: View {
    let state: AppState
    let runSelfTest: () -> Void
    @State private var section: Section? = .hosts
    @State private var openJob: String?

    enum Section: Hashable { case hosts, newJob, jobs }

    var body: some View {
        NavigationSplitView {
            List(selection: $section) {
                Label("Hosts", systemImage: "desktopcomputer").tag(Section.hosts)
                Label("New fine-tune", systemImage: "plus.circle").tag(Section.newJob)
                // The tag must be outermost, or the List can't select this row.
                Label("Jobs", systemImage: "list.bullet.rectangle")
                    .badge(state.jobs.current == nil ? 0 : 1)
                    .accessibilityLabel(state.jobs.current == nil ? "Jobs" : "Jobs, 1 running")
                    .tag(Section.jobs)
            }
            .navigationSplitViewColumnWidth(min: 170, ideal: 190)
        } detail: {
            switch section ?? .hosts {
            case .hosts: HostsView(hosts: state.hosts)
            case .newJob:
                NewJobView(hosts: state.hosts, jobs: state.jobs) { id in
                    openJob = id
                    section = .jobs
                }
            case .jobs: JobsView(jobs: state.jobs, hosts: state.hosts, open: $openJob)
            }
        }
        .toolbar {
            ToolbarItem(placement: .navigation) {
                Button("Run Self-test…", action: runSelfTest).help("Check this Mac end to end")
            }
        }
    }
}
