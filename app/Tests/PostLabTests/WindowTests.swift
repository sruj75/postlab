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

@MainActor @Test func theCodeStaysTheSameUntilNewKey() async throws {
    let keys = MemoryKeys()
    let (model, runner, _, _, _, _) = makeHost(keys: keys)
    #expect(model.pairingCode == nil && model.reach == nil)
    model.setAvailable(true)
    try await waitFor("a code") { model.pairingCode != nil }
    let code = try #require(model.pairingCode)
    #expect(PairingCode.parse(code.text) == code && code.key == keys.stored["host-key"])
    model.setAvailable(false)
    try await waitFor("off") { model.status == .off }
    #expect(model.pairingCode == nil && model.reach == nil)

    // PostLab was quit and opened again.
    let (again, runner2, _, _, _, _) = makeHost(keys: keys)
    again.setAvailable(true)
    try await waitFor("a code") { again.pairingCode != nil }
    #expect(again.pairingCode == code)
    let identity = keys.stored["host-identity"]
    await again.newKey()
    try await waitFor("a new code") { again.pairingCode != nil }
    #expect(again.pairingCode?.key != code.key)
    #expect(again.pairingCode?.endpointID == code.endpointID && keys.stored["host-identity"] == identity)
    again.setAvailable(false)
    try await waitUntil { runner.runningPIDs.isEmpty && runner2.runningPIDs.isEmpty }
}

@MainActor @Test func sharingSaysWhetherAFriendCanReachThisMac() async throws {
    let (model, runner, _, _, _, argsFile) = makeHost(env: ["FAKE_ENGINE_WIFI": "1"], offlineAfter: .milliseconds(500))
    let wifiOff = argsFile.appendingPathExtension("wifi")
    model.setAvailable(true)
    try await waitFor("reachable") { model.reach == .reachable }
    let code = try #require(model.pairingCode)
    try Data().write(to: wifiOff)
    try await waitFor("not reachable") { model.reach != .reachable }
    #expect(model.reach == .connecting)  // changing networks takes a moment: not an alarm yet
    try await waitFor("offline") { model.reach == .offline }
    #expect(model.pairingCode == code && model.status == .available)  // the code outlives the network
    try FileManager.default.removeItem(at: wifiOff)
    try await waitFor("reachable again") { model.reach == .reachable }
    #expect(model.pairingCode == code)
    model.setAvailable(false)
    try await waitUntil { runner.runningPIDs.isEmpty }
}

@MainActor @Test func anEngineThatNeverGetsOnlineIsOffline() async throws {
    let (model, runner, _, _, _, _) = makeHost(env: ["FAKE_ENGINE_OFFLINE": "1"], offlineAfter: .milliseconds(200))
    model.setAvailable(true)
    try await waitFor("offline") { model.reach == .offline }
    #expect(model.pairingCode != nil)
    model.setAvailable(false)
    try await waitUntil { runner.runningPIDs.isEmpty }
}

// MARK: - Jobs that still hold their host

@MainActor private func writeJob(_ jobs: JobsModel, _ id: String, host: String? = "h1", done: Bool = true,
                                 age: TimeInterval = 60, finished: Bool = false) throws {
    let folder = jobs.jobsDirectory.appendingPathComponent(id)
    try FileManager.default.createDirectory(at: folder.appendingPathComponent("adapter"), withIntermediateDirectories: true)
    try JobMeta(jobID: id, baseModel: "m", hostName: "Studio", hostID: host, datasetName: "d", steps: 1,
                createdAt: Date().addingTimeInterval(-age), finishedAt: finished ? Date() : nil).write(to: folder)
    try Data("weights".utf8).write(to: folder.appendingPathComponent("adapter/adapters.safetensors"))
    let last = done
        ? #"{"event":"done","first_loss":4.0,"final_loss":1.0,"session_id":"s_1","sampler_path":"postlab://s_1/sampler_weights/final"}"#
        : #"{"event":"cancelled"}"#
    try Data((last + "\n").utf8).write(to: folder.appendingPathComponent("progress.jsonl"))
}

@MainActor @Test func aDoneJobHoldsItsHostUntilFinished() throws {
    let (jobs, _, _, _) = makeJobs()
    try writeJob(jobs, "j_open", host: "a1")
    try writeJob(jobs, "j_finished", host: "b1", finished: true)
    try writeJob(jobs, "j_cancelled", host: "c1", done: false)
    try writeJob(jobs, "j_old", host: "d1", age: 25 * 3600)  // the host deleted it after 24 h
    jobs.reload()
    #expect(jobs.past.filter(\.dataOnHost).map(\.id) == ["j_open"])
    #expect(jobs.unfinishedJob(on: "a1")?.id == "j_open")
    #expect(jobs.unfinishedJob(on: "b1") == nil && jobs.unfinishedJob(on: "z1") == nil)
}

@MainActor @Test func finishingUpdatesTheList() async throws {
    let (jobs, _, _, _) = makeJobs()
    try writeJob(jobs, "j_open", host: fakeHost.endpointID)
    jobs.reload()
    #expect(jobs.unfinishedJob(on: fakeHost.endpointID) != nil)
    #expect(await jobs.finish("j_open", target: tryTarget) == .deleted)
    #expect(jobs.unfinishedJob(on: fakeHost.endpointID) == nil)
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
