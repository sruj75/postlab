import Foundation
import Testing
@testable import PostLabCore

// MARK: - The connection helper (SPEC-network: Renter side)

private let a = codeA.endpointID, b = codeB.endpointID

@MainActor
private func makeLinks(env: [String: String] = [:]) -> (LinkModel, ProcessRunner, (String) -> [String]) {
    let runner = ProcessRunner(gracePeriod: .milliseconds(500))
    let argsFile = tempDir().appendingPathComponent("args")
    let model = LinkModel(runner: runner, makeCommand: fakeCommands(env: env, argsFile: argsFile),
                          retryAfter: .milliseconds(20))
    let recorded = { (name: String) in
        ((try? String(contentsOf: argsFile.appendingPathExtension(name), encoding: .utf8)) ?? "")
            .split(separator: "\n").map(String.init)
    }
    return (model, runner, recorded)
}

@MainActor @Test func theHelperRunsOnlyWhileAHostIsPaired() async throws {
    let (links, runner, recorded) = makeLinks()
    links.keep([])
    #expect(runner.runningPIDs.isEmpty)
    links.keep([a])
    try await waitFor("a port") { links.port(for: a) == 45_001 }
    try await waitFor("the path") { links.path(for: a) == .direct }
    links.keep([a, b])
    try await waitFor("the second port") { links.port(for: b) == 45_002 }
    #expect(runner.runningPIDs.count == 1 && recorded("link-starts").count == 1)  // one helper for all hosts
    links.keep([b])
    #expect(links.port(for: a) == nil && links.path(for: a) == nil && links.port(for: b) == 45_002)
    try await waitFor("close") { recorded("link").last == #"{"cmd":"close","id":"\#(a)"}"# }
    links.keep([])
    try await waitUntil { runner.runningPIDs.isEmpty }
    try await Task.sleep(for: .milliseconds(150))
    #expect(runner.runningPIDs.isEmpty)  // ended on purpose: not started again
}

@MainActor @Test func pairingAgainWhileTheOldHelperIsLeavingWorks() async throws {
    // Remove the last host, then add one at once: the old helper's end must not disturb the new one.
    let (links, runner, _) = makeLinks()
    links.keep([a])
    try await waitFor("a port") { links.port(for: a) != nil }
    links.keep([])
    links.keep([a])
    try await waitFor("one helper") { links.path(for: a) == .direct && runner.runningPIDs.count == 1 }
    try await Task.sleep(for: .milliseconds(100))
    #expect(links.path(for: a) == .direct)
    links.keep([a, b])
    try await waitFor("the new helper still listens") { links.port(for: b) != nil }
    links.keep([])
    try await waitUntil { runner.runningPIDs.isEmpty }
}

@MainActor @Test func aKilledHelperComesBackOnTheSamePorts() async throws {
    let (links, runner, recorded) = makeLinks()
    links.keep([a])
    try await waitFor("a port") { links.port(for: a) != nil }
    links.keep([a, b])
    try await waitFor("both") { links.port(for: b) != nil }
    kill(try #require(runner.runningPIDs.first), SIGKILL)
    try await waitFor("a second helper with both links") { recorded("link").count == 4 }
    #expect(links.port(for: a) == 45_001 && links.port(for: b) == 45_002)
    #expect(Set(recorded("link").suffix(2)) == [#"{"cmd":"open","id":"\#(a)","port":45001}"#,
                                                #"{"cmd":"open","id":"\#(b)","port":45002}"#])
    try await waitFor("the path is known again") { links.path(for: a) == .direct }
    #expect(links.problem == nil)
    links.keep([])
    try await waitUntil { runner.runningPIDs.isEmpty }
}

@MainActor @Test func aPortTakenMeanwhileIsReplaced() async throws {
    let (links, runner, _) = makeLinks(env: ["FAKE_LINK_TAKEN": "45001"])
    links.keep([a])
    try await waitFor("a port") { links.port(for: a) == 45_001 }
    kill(try #require(runner.runningPIDs.first), SIGKILL)
    try await waitFor("another port") { links.port(for: a) == 46_001 }
    links.keep([])
    try await waitUntil { runner.runningPIDs.isEmpty }
}

@MainActor @Test func aHelperThatKeepsStoppingSaysWhy() async throws {
    let (links, runner, recorded) = makeLinks(env: ["FAKE_LINK_FAIL": "1"])
    links.keep([a])
    try await waitFor("a problem") { links.problem?.contains("No module named 'iroh'") == true }
    #expect(links.port(for: a) == nil && recorded("link-starts").count >= 2)
    links.keep([])
    #expect(links.problem == nil)
    try await waitUntil { runner.runningPIDs.isEmpty }
}

@MainActor @Test func theHelperNeverSeesAKey() async throws {
    let runner = ProcessRunner(gracePeriod: .milliseconds(500))
    let argsFile = tempDir().appendingPathComponent("args")
    let hosts = HostsModel(defaults: scratchDefaults(), keys: MemoryKeyStore(),
                           links: LinkModel(runner: runner, makeCommand: fakeCommands(env: [:], argsFile: argsFile)),
                           probe: FakeProbe())
    hosts.connect()
    let host = try hosts.add(codeA)
    #expect(hosts.linkedCount == 0)
    try await waitFor("a link") { hosts.linkedCount == 1 }
    #expect(hosts.connection(to: host.id)?.port == 45_001)
    try await waitFor("the path") { hosts.path(to: host.id) == .direct }
    let seen = try ["link", "link-args"].map { try String(contentsOf: argsFile.appendingPathExtension($0), encoding: .utf8) }
    #expect(!seen.joined().contains(codeA.key))
    hosts.disconnect()
    try await waitUntil { runner.runningPIDs.isEmpty }
}
