import PostLabCore
import SwiftUI

/// Rent mode's dashboard (SPEC-app-rent): Hosts · New fine-tune · Jobs.
struct RentView: View {
    let state: AppState
    let runSelfTest: () -> Void
    @State private var section: Section? = .hosts

    enum Section: Hashable { case hosts, newJob, jobs }

    var body: some View {
        NavigationSplitView {
            List(selection: $section) {
                Label("Hosts", systemImage: "desktopcomputer").tag(Section.hosts)
                Label("New fine-tune", systemImage: "plus.circle").tag(Section.newJob)
                Label("Jobs", systemImage: "list.bullet.rectangle").tag(Section.jobs)
            }
            .navigationSplitViewColumnWidth(min: 170, ideal: 190)
        } detail: {
            switch section ?? .hosts {
            case .hosts: HostsView(hosts: state.hosts)
            case .newJob, .jobs:
                ContentUnavailableView("Not yet", systemImage: "hammer",
                                       description: Text("Training from the app arrives in the next build. "
                                                         + "Until then, Run Self-test checks this Mac end to end."))
                    .toolbar { Button("Run Self-test…", action: runSelfTest) }
            }
        }
    }
}
