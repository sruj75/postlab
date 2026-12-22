import Foundation
import Testing
@testable import PostLabCore

// MARK: - Pairing code (made by Host, parsed by Rent)

@Test func pairingCodeRoundTrips() throws {
    let code = PairingCode(host: "100.101.102.103", port: 8790, key: "AbC-_0123456789xyzXYZ")
    #expect(code.text == "postlab://pair?h=100.101.102.103:8790&k=AbC-_0123456789xyzXYZ")
    #expect(PairingCode.parse(code.text) == code)
    #expect(PairingCode.parse("  \(code.text)\n") == code)  // pasted with whitespace
    #expect(code.baseURL.absoluteString == "http://100.101.102.103:8790")
}

@Test func aRealGeneratedKeyRoundTrips() {
    let code = PairingCode(host: "100.64.0.1", port: 8790, key: KeyFile.generate())
    #expect(PairingCode.parse(code.text) == code)
}

@Test(arguments: [
    "", "hello", "http://pair?h=1.2.3.4:8790&k=0123456789abcdef",
    "postlab://other?h=1.2.3.4:8790&k=0123456789abcdef",
    "postlab://pair?k=0123456789abcdef",
    "postlab://pair?h=1.2.3.4&k=0123456789abcdef",
    "postlab://pair?h=1.2.3.4:0&k=0123456789abcdef",
    "postlab://pair?h=1.2.3.4:70000&k=0123456789abcdef",
    "postlab://pair?h=1.2.3.4:8790",
    "postlab://pair?h=1.2.3.4:8790&k=short",
    "postlab://pair?h=1.2.3.4:8790&k=has space in it 1234",
    "postlab://pair?h=1.2.3.4:8790&k=0123456789abcdef%0Aextra",
    "postlab://pair?h=bad host:8790&k=0123456789abcdef",
    "postlab://pair?h=1.2.3.4:8790&k=0123456789abcdef&h=5.6.7.8:1",
])
func badPairingCodesAreRejected(_ text: String) {
    #expect(PairingCode.parse(text) == nil)
}

// MARK: - Interfaces

@Test(arguments: [
    ("100.64.0.1", true), ("100.127.255.254", true), ("100.101.102.103", true),
    ("100.128.0.1", false), ("100.63.255.255", false), ("192.168.1.5", false),
    ("10.0.0.1", false), ("127.0.0.1", false), ("not an ip", false), ("100.64.0", false),
])
func tailscaleRangeIs100_64Slash10(ip: String, yes: Bool) {
    #expect(Network.isTailscale(ip) == yes)
}

@Test func tailscaleAddressIsPickedFromTheInterfaces() {
    let list = [
        Network.Interface(name: "lo0", address: "127.0.0.1"),
        Network.Interface(name: "en0", address: "192.168.1.5"),
        Network.Interface(name: "utun4", address: "100.101.102.103"),
    ]
    #expect(Network.tailscaleAddress(in: list) == "100.101.102.103")
    #expect(Network.tailscaleAddress(in: Array(list.prefix(2))) == nil)
}

@Test func realInterfacesAreIPv4Only() {
    // lo0 also has ::1 and fe80::1; those must not show up as made-up IPv4 addresses.
    #expect(Network.interfaces().filter { $0.name == "lo0" }.map(\.address) == ["127.0.0.1"])
}

// MARK: - Engine log lines

@Test func engineEventsDecode() {
    #expect(EngineEvent.parse(#"{"event":"engine_ready","port":8790,"addresses":["127.0.0.1","100.64.0.1"]}"#)
            == .ready(port: 8790, addresses: ["127.0.0.1", "100.64.0.1"]))
    #expect(EngineEvent.parse(#"{"event":"session_started","session":"s_1","base_model":"m"}"#)
            == .sessionStarted(session: "s_1", baseModel: "m"))
    #expect(EngineEvent.parse(#"{"event":"train_step","session":"s_1","step":3,"tokens":90,"loss":1.5,"memory_gb":1.25}"#)
            == .trainStep(session: "s_1", step: 3, tokens: 90, loss: 1.5, memoryGB: 1.25))
    #expect(EngineEvent.parse(#"{"event":"train_step","session":"s_1","step":3,"tokens":90,"loss":null,"memory_gb":0.0}"#)
            == .trainStep(session: "s_1", step: 3, tokens: 90, loss: nil, memoryGB: 0))
    for ended in ["session_deleted", "session_expired"] {
        #expect(EngineEvent.parse(#"{"event":"\#(ended)","session":"s_1"}"#) == .sessionEnded(session: "s_1"))
    }
    #expect(EngineEvent.parse(#"{"event":"session_unloaded","session":"s_1","reason":"idle"}"#)
            == .sessionEnded(session: "s_1"))
    #expect(EngineEvent.parse(#"{"event":"request","route":"/v1/health","status":200}"#) == nil)
    #expect(EngineEvent.parse("not json") == nil)
}

// MARK: - Host model

final class MemoryKeys: KeyStore, @unchecked Sendable {
    var stored: [String: String] = [:]
    func get(_ account: String) throws -> String? { stored[account] }
    func set(_ secret: String, for account: String) throws { stored[account] = secret }
    func delete(_ account: String) throws { stored[account] = nil }
}

actor FakeEngineClient: EngineClient {
    var deleted: [(String, String, Int)] = []
    var reasons: [StopReason] = []
    var failure: (any Error)?
    func deleteSession(_ session: String, key: String, port: Int, reason: StopReason) async throws {
        deleted.append((session, key, port))
        reasons.append(reason)
        if let failure { throw failure }
    }
    func fail(with error: any Error) { failure = error }
    func calls() -> [(String, String, Int)] { deleted }
    func stopReasons() -> [StopReason] { reasons }
}

@MainActor final class FakePower: PowerSource {
    var state: PowerState
    let hasBattery: Bool
    var batteryPercent: Int?
    private var handlers: [@MainActor (PowerState) -> Void] = []
    init(_ state: PowerState = .ac, hasBattery: Bool = true, percent: Int? = 100) {
        self.state = state
        self.hasBattery = hasBattery
        batteryPercent = hasBattery ? percent : nil
    }
    func watch(_ onChange: @escaping @MainActor (PowerState) -> Void) { handlers.append(onChange) }
    func set(_ new: PowerState, percent: Int? = nil) {
        state = new
        if let percent { batteryPercent = percent }
        handlers.forEach { $0(new) }
    }
}

@MainActor final class FakeSleep: SleepBlocker {
    private(set) var isHeld = false
    private(set) var begins = 0
    func begin() {
        if !isHeld { begins += 1 }
        isHeld = true
    }
    func end() { isHeld = false }
}

@MainActor
func makeHost(env: [String: String] = [:], interfaces: [Network.Interface] = [], network: NetworkBox? = nil,
              settings: HostSettings? = nil, power: FakePower = FakePower(), sleep: FakeSleep = FakeSleep())
    -> (HostModel, ProcessRunner, MemoryKeys, FakeEngineClient, URL, URL) {
    let runner = ProcessRunner(gracePeriod: .milliseconds(500))
    let dir = tempDir()
    let argsFile = dir.appendingPathComponent("args")
    let keys = MemoryKeys()
    let client = FakeEngineClient()
    let model = HostModel(
        runner: runner, makeCommand: fakeCommands(env: env, argsFile: argsFile), keys: keys,
        settings: settings ?? HostSettings(defaults: scratchDefaults()), runDirectory: dir,
        memoryGB: 16, interfaces: { network.map { box in MainActor.assumeIsolated { box.list } } ?? interfaces }, client: client, power: power, sleep: sleep)
    return (model, runner, keys, client, dir, argsFile)
}

@MainActor
func waitFor(_ what: String, _ condition: @MainActor () -> Bool) async throws {
    for _ in 0..<250 where !condition() { try await Task.sleep(for: .milliseconds(20)) }
    #expect(condition(), "timed out waiting for \(what)")
}

@MainActor @Test func turningOnStartsTheEngineWithTheSettings() async throws {
    let settings = HostSettings(defaults: scratchDefaults())
    settings.memoryCapPercent = 50
    settings.onlyOnPower = true
    settings.allowLAN = true
    let (model, runner, keys, _, _, argsFile) = makeHost(settings: settings)
    model.setAvailable(true)
    try await waitFor("available") { model.status == .available }
    let args = try String(contentsOf: URL(fileURLWithPath: argsFile.path + ".engine"), encoding: .utf8)
    #expect(args.contains("--port 8790"))
    #expect(args.contains("--max-model-gb 8.0"))  // 50% of 16 GB
    #expect(args.contains("--only-on-power") && args.contains("--bind-lan"))
    // The key is created once, kept in the key store, and reaches the engine only via the file.
    let key = try #require(keys.stored["host-key"])
    #expect(key.count >= 43 && !args.contains(key))
    #expect(try String(contentsOf: URL(fileURLWithPath: argsFile.path + ".engine-key"), encoding: .utf8) == key)
    model.setAvailable(false)
    try await waitUntil { runner.runningPIDs.isEmpty }
}

@MainActor @Test func defaultSettingsOmitTheOptionalFlags() async throws {
    let settings = HostSettings(defaults: scratchDefaults())
    settings.onlyOnPower = false
    let (model, runner, _, _, _, argsFile) = makeHost(settings: settings)
    model.setAvailable(true)
    try await waitFor("available") { model.status == .available }
    let args = try String(contentsOf: URL(fileURLWithPath: argsFile.path + ".engine"), encoding: .utf8)
    #expect(args.contains("--max-model-gb 12.0"))  // the 75% default
    #expect(!args.contains("--only-on-power") && !args.contains("--bind-lan"))
    model.setAvailable(false)
    try await waitUntil { runner.runningPIDs.isEmpty }
}

@Test func hostSettingsDefaults() {
    let s = HostSettings(defaults: scratchDefaults())
    #expect(s.memoryCapPercent == 75 && s.onlyOnPower && !s.allowLAN)
    s.memoryCapPercent = 95
    #expect(s.memoryCapPercent == 90)  // clamped to 25–90
    s.memoryCapPercent = 10
    #expect(s.memoryCapPercent == 25)
}

@Test func anOutOfRangeStoredCapIsClamped() {
    let defaults = scratchDefaults()
    defaults.set(200, forKey: "host.memoryCapPercent")
    #expect(HostSettings(defaults: defaults).memoryCapPercent == 90)
}

@MainActor @Test func theKeyIsReusedAcrossRestarts() async throws {
    let (model, runner, keys, _, _, _) = makeHost()
    keys.stored["host-key"] = "existing-key-0123456789"
    model.setAvailable(true)
    try await waitFor("available") { model.status == .available }
    #expect(keys.stored["host-key"] == "existing-key-0123456789")
    model.setAvailable(false)
    try await waitUntil { runner.runningPIDs.isEmpty }
}

@Test func lanAddressIsAPrivateAddressOnWiFiOrEthernet() {
    let en0 = Network.Interface(name: "en0", address: "192.168.1.5")
    #expect(Network.lanAddress(in: [
        Network.Interface(name: "lo0", address: "127.0.0.1"),
        Network.Interface(name: "utun4", address: "100.101.102.103"),
        Network.Interface(name: "bridge100", address: "192.168.64.1"),  // VMs, not the LAN
        en0,
    ]) == "192.168.1.5")
    #expect(Network.lanAddress(in: [Network.Interface(name: "en1", address: "169.254.3.4"),
                                    Network.Interface(name: "en7", address: "10.0.0.2")]) == "10.0.0.2")
    #expect(Network.lanAddress(in: [Network.Interface(name: "en0", address: "172.16.0.9")]) == "172.16.0.9")
    #expect(Network.lanAddress(in: [Network.Interface(name: "en0", address: "172.32.0.9")]) == nil)
    #expect(Network.lanAddress(in: [Network.Interface(name: "en0", address: "8.8.8.8")]) == nil)
    #expect(Network.lanAddress(in: [Network.Interface(name: "bridge100", address: "192.168.64.1")]) == nil)
}

@MainActor @Test func withAllowLANThePairingCodeUsesTheLAN() async throws {
    let settings = HostSettings(defaults: scratchDefaults())
    settings.allowLAN = true
    let lan = Network.Interface(name: "en0", address: "192.168.1.5")
    let (model, runner, keys, _, _, _) = makeHost(interfaces: [lan], settings: settings)
    model.setAvailable(true)
    try await waitFor("available") { model.status == .available }
    let code = try #require(model.pairingCode)
    #expect(code == PairingCode(host: "192.168.1.5", port: 8790, key: keys.stored["host-key"] ?? ""))
    #expect(model.pairingOverLAN)
    model.setAvailable(false)
    try await waitUntil { runner.runningPIDs.isEmpty }

    // Off the Wi-Fi, Tailscale still works: the engine listens on every interface.
    let only = [Network.Interface(name: "utun3", address: "100.70.1.2")]
    let (ts, tsRunner, _, _, _, _) = makeHost(interfaces: only, settings: settings)
    ts.setAvailable(true)
    try await waitFor("available") { ts.status == .available }
    #expect(ts.pairingCode?.host == "100.70.1.2" && !ts.pairingOverLAN)
    ts.setAvailable(false)
    try await waitUntil { tsRunner.runningPIDs.isEmpty }
}

@MainActor @Test func pairingCodeNeedsATailscaleAddress() async throws {
    let (none, _, _, _, _, _) = makeHost(interfaces: [Network.Interface(name: "en0", address: "192.168.1.5")])
    none.setAvailable(true)
    try await waitFor("available") { none.status == .available }
    #expect(none.tailscaleAddress == nil && none.pairingCode == nil)
    none.setAvailable(false)

    let (ts, runner, keys, _, _, _) = makeHost(interfaces: [Network.Interface(name: "utun3", address: "100.70.1.2")])
    ts.setAvailable(true)
    try await waitFor("available") { ts.status == .available }
    let code = try #require(ts.pairingCode)
    #expect(code == PairingCode(host: "100.70.1.2", port: 8790, key: keys.stored["host-key"] ?? ""))
    ts.setAvailable(false)
    try await waitUntil { runner.runningPIDs.isEmpty }
}

@MainActor @Test func theCurrentJobComesFromEngineLines() async throws {
    let (model, runner, _, _, _, _) = makeHost(env: ["FAKE_ENGINE_JOB": "1"])
    model.setAvailable(true)
    try await waitFor("step 2") { model.job?.step == 2 }
    let job = try #require(model.job)
    #expect(model.status == .training)
    #expect(job.sessionID == "s_abc123")
    #expect(job.baseModel == "mlx-community/Qwen2.5-0.5B-Instruct-4bit")
    #expect(job.tokens == 1600 && job.loss == 3.3 && job.memoryGB == 1.3)
    model.setAvailable(false)
    try await waitUntil { runner.runningPIDs.isEmpty }
}

@MainActor @Test func aSessionEndingGoesBackToAvailable() async throws {
    let (model, runner, _, _, _, _) = makeHost(env: ["FAKE_ENGINE_JOB": "1", "FAKE_ENGINE_JOB_END": "1"])
    model.setAvailable(true)
    try await waitFor("training") { model.status == .training }
    try await waitFor("ended") { model.status == .available }
    #expect(model.job == nil)
    model.setAvailable(false)
    try await waitUntil { runner.runningPIDs.isEmpty }
}

@MainActor @Test func stopJobDeletesTheSessionWithTheHostKey() async throws {
    let (model, runner, keys, client, _, _) = makeHost(env: ["FAKE_ENGINE_JOB": "1"])
    model.setAvailable(true)
    try await waitFor("job") { model.job != nil }
    await model.stopJob()
    let calls = await client.calls()
    #expect(calls.count == 1)
    #expect(calls.first?.0 == "s_abc123" && calls.first?.1 == keys.stored["host-key"] && calls.first?.2 == 8790)
    #expect(await client.stopReasons() == [.stoppedByHost])
    model.setAvailable(false)
    try await waitUntil { runner.runningPIDs.isEmpty }
}

@MainActor @Test func aFailedStopsNoticeGoesWhenTheJobEnds() async throws {
    let (model, runner, _, client, _, _) = makeHost(
        env: ["FAKE_ENGINE_JOB": "1", "FAKE_ENGINE_JOB_END": "1", "FAKE_ENGINE_JOB_END_DELAY": "1"])
    await client.fail(with: URLError(.timedOut))
    model.setAvailable(true)
    try await waitFor("job") { model.job != nil }
    await model.stopJob()
    #expect(model.notice?.hasPrefix("Couldn't stop the job") == true)
    try await waitFor("ended") { model.job == nil }
    #expect(model.notice == nil)
    model.setAvailable(false)
    try await waitUntil { runner.runningPIDs.isEmpty }
}

@Test func stopJobTellsTheEngineTheHostStoppedIt() throws {
    let battery = try #require(LocalEngineClient.stopRequest(
        session: "s_abc123", key: "k", port: 8790, reason: .onBattery))
    #expect(battery.url?.query == "reason=on_battery")
    let r = try #require(LocalEngineClient.stopRequest(
        session: "s_abc123", key: "k-0123456789abcdef", port: 8790, reason: .stoppedByHost))
    #expect(r.httpMethod == "DELETE")
    #expect(r.url?.absoluteString == "http://127.0.0.1:8790/v1/sessions/s_abc123?reason=stopped_by_host")
    #expect(r.value(forHTTPHeaderField: "Authorization") == "Bearer k-0123456789abcdef")
    // It waits for the step in flight (G3: 15 s timed out on battery), which on a big model
    // can take a while; it's loopback, so there's no network to give up on.
    #expect(r.timeoutInterval >= 120)
    // A session id can't smuggle in a path or a query.
    for odd in ["../x", "a?b", "a/b", "", "a b"] {
        #expect(LocalEngineClient.stopRequest(session: odd, key: "k", port: 1, reason: .stoppedByHost) == nil)
    }
}

@MainActor @Test func turningOffEndsTheSessionAndLeavesNoChild() async throws {
    let (model, runner, _, client, dir, _) = makeHost(env: ["FAKE_ENGINE_JOB": "1"])
    model.setAvailable(true)
    try await waitFor("job") { model.job != nil }
    model.setAvailable(false)
    try await waitFor("off") { model.status == .off }
    try await waitUntil { runner.runningPIDs.isEmpty }
    #expect(await client.calls().map(\.0) == ["s_abc123"])
    #expect(model.job == nil)
    let keys = try FileManager.default.contentsOfDirectory(atPath: dir.path).filter { $0.hasSuffix(".key") }
    #expect(keys.isEmpty)
}

@MainActor @Test func newKeyRotatesAndRestartsTheEngine() async throws {
    let (model, runner, keys, _, _, argsFile) = makeHost()
    model.setAvailable(true)
    try await waitFor("available") { model.status == .available }
    let old = try #require(keys.stored["host-key"])
    await model.newKey()
    let new = try #require(keys.stored["host-key"])
    #expect(new != old)
    try await waitFor("available again") { model.status == .available }
    try await waitFor("engine got the new key") {
        (try? String(contentsOf: URL(fileURLWithPath: argsFile.path + ".engine-key"), encoding: .utf8)) == new
    }
    #expect(runner.runningPIDs.count == 1)
    model.setAvailable(false)
    try await waitUntil { runner.runningPIDs.isEmpty }
}

@MainActor @Test func newKeyWhileOffJustRotates() async throws {
    let (model, runner, keys, _, _, _) = makeHost()
    keys.stored["host-key"] = "old-key-0123456789abc"
    await model.newKey()
    #expect(keys.stored["host-key"] != "old-key-0123456789abc")
    #expect(model.status == .off && runner.runningPIDs.isEmpty)
}

@MainActor @Test func anEngineCrashShowsAnError() async throws {
    let (model, _, _, _, _, _) = makeHost(env: ["FAKE_ENGINE_DIE": "1"])
    model.setAvailable(true)
    try await waitFor("error") { if case .error = model.status { true } else { false } }
    guard case .error(let message) = model.status else { return }
    #expect(message.contains("3"))
    #expect(model.isAvailable == false)
}

@MainActor @Test func anEngineThatCannotStartShowsItsStderr() async throws {
    let (model, _, _, _, _, _) = makeHost(env: ["FAKE_ENGINE_FAIL": "1"])
    model.setAvailable(true)
    try await waitFor("error") { if case .error = model.status { true } else { false } }
    guard case .error(let message) = model.status else { return }
    // Only the last line: a traceback's opening lines mean nothing in a menu.
    #expect(message == "The engine stopped (exit code 1): ModuleNotFoundError: No module named 'mlx'")
}

@Test func thisMacReportsAChipAndMemory() {
    #expect(ThisMac.chip.hasPrefix("Apple"))
    #expect(ThisMac.memoryGB >= 8)
}
