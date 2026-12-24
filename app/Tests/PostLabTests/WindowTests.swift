import Foundation
import Testing
@testable import PostLabCore

// MARK: - One window, no modes (SPEC-app-window)

@Test func theLastPageIsRemembered() {
    let defaults = scratchDefaults()
    let store = LaunchStore(defaults: defaults)
    #expect(!store.started && store.section == .hosts)
    store.started = true
    store.section = .share
    #expect(LaunchStore(defaults: defaults).started && LaunchStore(defaults: defaults).section == .share)
    defaults.set("bogus", forKey: "section")
    #expect(LaunchStore(defaults: defaults).section == .hosts)
}

@Test(arguments: [("host", AppSection.share), ("rent", .hosts)])
func aMacThatChoseAModeSkipsTheQuestion(mode: String, section: AppSection) {
    let defaults = scratchDefaults()
    defaults.set(mode, forKey: "mode")
    let store = LaunchStore(defaults: defaults)
    #expect(store.started && store.section == section)
    store.section = .jobs  // from then on the last page wins
    #expect(store.section == .jobs)
}

@Test func mainScreenFollowsSetup() {
    #expect(MainScreen.for(started: false, runtimeReady: true) == .welcome)
    #expect(MainScreen.for(started: false, runtimeReady: false) == .welcome)
    #expect(MainScreen.for(started: true, runtimeReady: false) == .setup)  // also after an upgrade
    #expect(MainScreen.for(started: true, runtimeReady: true) == .home)
}

@Test func everySharingStateReadsInWords() {
    let all: [HostModel.Status] = [.off, .starting, .available, .training, .paused, .lowBattery, .error("Port in use")]
    #expect(Set(all.map(\.title)).count == all.count)
    #expect(all.allSatisfy { !$0.title.isEmpty && !$0.detail.isEmpty })
    #expect(HostModel.Status.error("Port in use").detail == "Port in use")
    // Beside the menu bar icon, only what the owner should notice.
    #expect(all.map(\.badge) == [nil, "On", "On", "Training", "Paused", "Paused", "Error"])
    #expect(all.map(\.menuBarText) == [nil, nil, nil, "Training", "Paused", "Paused", nil])
}

@Test func quittingAsksOnlyWhenAJobWouldBeLost() {
    #expect(QuitWarning.text(friendsJob: false, ownJob: false) == nil)
    #expect(QuitWarning.text(friendsJob: true, ownJob: false)?.contains("friend's job") == true)
    #expect(QuitWarning.text(friendsJob: false, ownJob: true)?.contains("Your fine-tune") == true)
    #expect(QuitWarning.text(friendsJob: true, ownJob: true)?.contains("friend's job") == true)
    // Quitting gives the recipe 2 s to close its session, so the host may stay busy (SPEC-app-rent).
    #expect(QuitWarning.text(friendsJob: false, ownJob: true)?.contains("30 minutes") == true)
}

// MARK: - Connect a friend

@MainActor final class NetworkBox {
    var list: [Network.Interface]
    init(_ list: [Network.Interface]) { self.list = list }
}

private let wifi = Network.Interface(name: "en0", address: "192.168.1.5")
private let tailscale = Network.Interface(name: "utun3", address: "100.70.1.2")

@MainActor @Test func theChosenNetworkDecidesTheAddressInTheCode() async throws {
    let settings = HostSettings(defaults: scratchDefaults())
    let (model, runner, _, _, _, _) = makeHost(interfaces: [wifi, tailscale], settings: settings)
    model.setAvailable(true)
    try await waitFor("available") { model.status == .available }
    #expect(model.pairingCode?.host == "100.70.1.2" && !model.pairingOverLAN)
    settings.allowLAN = true
    model.applySettings()
    try await waitFor("the Wi-Fi code") { model.pairingCode?.host == "192.168.1.5" }
    #expect(model.pairingOverLAN)
    model.setAvailable(false)
    try await waitUntil { runner.runningPIDs.isEmpty }
}

@MainActor @Test func tailscaleArrivingWhileSharingRestartsAnIdleEngine() async throws {
    let box = NetworkBox([wifi])
    let (model, runner, _, _, _, _) = makeHost(network: box)
    model.setAvailable(true)
    try await waitFor("available") { model.status == .available }
    #expect(model.pairingCode == nil)
    let first = runner.runningPIDs
    model.checkNetwork()  // nothing changed: no restart
    try await Task.sleep(for: .milliseconds(100))
    #expect(runner.runningPIDs == first)
    box.list = [wifi, tailscale]
    model.checkNetwork()
    try await waitFor("a code") { model.pairingCode?.host == "100.70.1.2" }
    #expect(runner.runningPIDs != first)  // the engine binds its addresses at start
    model.setAvailable(false)
    try await waitUntil { runner.runningPIDs.isEmpty }
}

@MainActor @Test func aNetworkChangeDuringAJobWaits() async throws {
    let box = NetworkBox([wifi])
    let (model, runner, _, _, _, _) = makeHost(env: ["FAKE_ENGINE_JOB": "1"], network: box)
    model.setAvailable(true)
    try await waitFor("training") { model.status == .training }
    let pid = runner.runningPIDs
    box.list = [tailscale]
    model.checkNetwork()
    try await Task.sleep(for: .milliseconds(200))
    #expect(runner.runningPIDs == pid && model.status == .training)
    #expect(model.pairingCode == nil)  // the engine isn't listening there yet
    model.setAvailable(false)
    try await waitUntil { runner.runningPIDs.isEmpty }
}

@MainActor @Test func leavingWiFiDuringAJobSaysItIsStillOpenThere() async throws {
    let settings = HostSettings(defaults: scratchDefaults())
    settings.allowLAN = true
    let (model, runner, _, _, _, _) = makeHost(env: ["FAKE_ENGINE_JOB": "1"], interfaces: [wifi, tailscale], settings: settings)
    model.setAvailable(true)
    try await waitFor("training") { model.status == .training }
    #expect(!model.networkChangePending)
    settings.allowLAN = false
    model.applySettings()
    #expect(model.networkChangePending && model.pairingOverLAN)  // the engine still listens on Wi-Fi
    settings.allowLAN = true
    model.applySettings()
    #expect(!model.networkChangePending)
    settings.memoryCapPercent = 50
    model.applySettings()
    #expect(model.settingsPending && !model.networkChangePending)
    model.setAvailable(false)
    try await waitUntil { runner.runningPIDs.isEmpty }
}

@MainActor @Test func theNetworkIsKnownBeforeSharingIsOn() {
    let (model, _, _, _, _, _) = makeHost(interfaces: [wifi, tailscale])
    model.checkNetwork()
    #expect(model.lanAddress == "192.168.1.5" && model.tailscaleAddress == "100.70.1.2" && model.pairingCode == nil)
}

// MARK: - Jobs that still hold their host

@MainActor private func writeJob(_ jobs: JobsModel, _ id: String, host: String = "h:1", done: Bool = true,
                                 age: TimeInterval = 60, finished: Bool = false) throws {
    let folder = jobs.jobsDirectory.appendingPathComponent(id)
    try FileManager.default.createDirectory(at: folder.appendingPathComponent("adapter"), withIntermediateDirectories: true)
    try JobMeta(jobID: id, baseModel: "m", hostName: host, datasetName: "d", steps: 1,
                createdAt: Date().addingTimeInterval(-age), finishedAt: finished ? Date() : nil).write(to: folder)
    try Data("weights".utf8).write(to: folder.appendingPathComponent("adapter/adapters.safetensors"))
    let last = done
        ? #"{"event":"done","first_loss":4.0,"final_loss":1.0,"session_id":"s_1","sampler_path":"postlab://s_1/sampler_weights/final"}"#
        : #"{"event":"cancelled"}"#
    try Data((last + "\n").utf8).write(to: folder.appendingPathComponent("progress.jsonl"))
}

@MainActor @Test func aDoneJobHoldsItsHostUntilFinished() throws {
    let (jobs, _, _, _) = makeJobs()
    try writeJob(jobs, "j_open", host: "a:1")
    try writeJob(jobs, "j_finished", host: "b:1", finished: true)
    try writeJob(jobs, "j_cancelled", host: "c:1", done: false)
    try writeJob(jobs, "j_old", host: "d:1", age: 25 * 3600)  // the host deleted it after 24 h
    jobs.reload()
    #expect(jobs.past.filter(\.dataOnHost).map(\.id) == ["j_open"])
    #expect(jobs.unfinishedJob(on: "a:1")?.id == "j_open")
    #expect(jobs.unfinishedJob(on: "b:1") == nil && jobs.unfinishedJob(on: "z:1") == nil)
}

@MainActor @Test func finishingUpdatesTheList() async throws {
    let (jobs, _, _, _) = makeJobs()
    try writeJob(jobs, "j_open", host: tryTarget.hostName)
    jobs.reload()
    #expect(jobs.unfinishedJob(on: tryTarget.hostName) != nil)
    #expect(await jobs.finish("j_open", target: tryTarget) == .deleted)
    #expect(jobs.unfinishedJob(on: tryTarget.hostName) == nil)
}

@MainActor @Test func savingTheAdapterCopiesIt() throws {
    let (jobs, _, dir, _) = makeJobs()
    try writeJob(jobs, "j_open")
    let target = dir.appendingPathComponent("saved")
    try jobs.saveAdapter(of: "j_open", to: target)
    let file = target.appendingPathComponent("adapters.safetensors")
    #expect(try String(contentsOf: file, encoding: .utf8) == "weights")
    // The job keeps its own copy, and saving over an earlier one (the panel asked) replaces it.
    #expect(FileManager.default.fileExists(
        atPath: jobs.jobsDirectory.appendingPathComponent("j_open/adapter/adapters.safetensors").path))
    try Data("old".utf8).write(to: file)
    try jobs.saveAdapter(of: "j_open", to: target)
    #expect(try String(contentsOf: file, encoding: .utf8) == "weights")
    #expect(throws: (any Error).self) { try jobs.saveAdapter(of: "j_missing", to: target) }
    #expect(FileManager.default.fileExists(atPath: file.path))  // a failure leaves the old copy
}

@MainActor @Test func savingTheAdapterNeverReplacesSomethingElse() throws {
    let (jobs, _, dir, _) = makeJobs()
    try writeJob(jobs, "j_open")
    let other = dir.appendingPathComponent("Thesis")
    try FileManager.default.createDirectory(at: other, withIntermediateDirectories: true)
    let mine = other.appendingPathComponent("thesis.txt")
    try Data("irreplaceable".utf8).write(to: mine)
    #expect(throws: JobsModel.NotAnAdapter.self) { try jobs.saveAdapter(of: "j_open", to: other) }
    #expect(throws: JobsModel.NotAnAdapter.self) { try jobs.saveAdapter(of: "j_open", to: mine) }
    #expect(try String(contentsOf: mine, encoding: .utf8) == "irreplaceable")
    // Finder adds .DS_Store to a folder it showed; that's still our adapter.
    let ours = dir.appendingPathComponent("saved")
    try jobs.saveAdapter(of: "j_open", to: ours)
    try Data().write(to: ours.appendingPathComponent(".DS_Store"))
    try jobs.saveAdapter(of: "j_open", to: ours)
}

@Test func aDatasetIsCheckedAgainAfterItChanges() throws {
    let file = tempDir().appendingPathComponent("d.jsonl")
    try Data("bad".utf8).write(to: file)
    let first = DatasetVersion(file: file, baseModel: "m")
    let ok = DatasetCheck.ok(examples: 1, tokens: 1, truncated: 0)
    #expect(first == DatasetVersion(file: file, baseModel: "m"))
    #expect(!DatasetVersion.needsCheck(first, last: first, result: ok))
    // A problem is never kept: it may have been the network, or the file is fixed by now.
    #expect(DatasetVersion.needsCheck(first, last: first, result: .problem("line 1")))
    #expect(DatasetVersion.needsCheck(first, last: nil, result: nil))
    #expect(DatasetVersion.needsCheck(DatasetVersion(file: file, baseModel: "other"), last: first, result: ok))
    try Data("changed".utf8).write(to: file)
    #expect(DatasetVersion.needsCheck(DatasetVersion(file: file, baseModel: "m"), last: first, result: ok))
}

@Test func theLastSelfTestIsReadBack() throws {
    let dir = tempDir()
    #expect(SelfTestReport.latest(in: dir) == nil)
    try Data(#"{"date":"2026-12-20T10:00:00Z","passed":false}"#.utf8).write(to: dir.appendingPathComponent("selftest-2026-12-20T10-00-00Z.json"))
    try Data(#"{"date":"2026-12-21T10:00:00Z","passed":true}"#.utf8).write(to: dir.appendingPathComponent("selftest-2026-12-21T10-00-00Z.json"))
    let last = try #require(SelfTestReport.latest(in: dir))
    #expect(last.passed && last.date == ISO8601DateFormatter().date(from: "2026-12-21T10:00:00Z"))
}
