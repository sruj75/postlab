import Foundation
import Testing
@testable import PostLabCore

// MARK: - Pairing codes, as Rent mode reads them (SPEC-app-rent: Add host)

@Test(arguments: [
    ("", PairingProblem.empty),
    ("   ", .empty),
    ("hello there", .notAPairingCode),
    ("http://100.64.0.1:8790", .notAPairingCode),
    ("postlab://other?h=100.64.0.1:8790&k=0123456789abcdef", .notAPairingCode),
    ("postlab://pair?k=0123456789abcdef", .missingAddress),
    ("postlab://pair?h=&k=0123456789abcdef", .missingAddress),
    ("postlab://pair?h=100.64.0.1&k=0123456789abcdef", .badAddress),
    ("postlab://pair?h=100.64.0.1:99999&k=0123456789abcdef", .badAddress),
    ("postlab://pair?h=bad%20host:8790&k=0123456789abcdef", .badAddress),
    ("postlab://pair?h=100.64.0.1:8790", .missingKey),
    ("postlab://pair?h=100.64.0.1:8790&k=", .missingKey),
    ("postlab://pair?h=100.64.0.1:8790&k=short", .badKey),
    ("postlab://pair?h=100.64.0.1:8790&k=0123456789abcdef%0A", .badKey),
    ("postlab://pair?h=1.2.3.4:1&h=5.6.7.8:2&k=0123456789abcdef", .notAPairingCode),
])
func badCodesSayWhatIsWrong(text: String, problem: PairingProblem) {
    #expect(PairingCode.check(text) == .failure(problem))
    #expect(PairingCode.parse(text) == nil)
}

@Test func everyProblemHasAPlainMessage() {
    for p in PairingProblem.allCases {
        #expect(p.message.count > 20 && p.message.hasSuffix("."))
        #expect(!p.message.contains("nil") && !p.message.contains("URL"))
    }
    #expect(PairingProblem.notAPairingCode.message.contains("postlab://pair"))
}

@Test(arguments: [
    ("100.64.0.1", "100.64.0.1", 8790),
    ("100.64.0.1:9000", "100.64.0.1", 9000),
    (" http://100.64.0.1:8790/ ", "100.64.0.1", 8790),
    ("friends-mac.tail1234.ts.net", "friends-mac.tail1234.ts.net", 8790),
])
func manualAddressesAreAccepted(address: String, host: String, port: Int) throws {
    let code = try PairingCode.manual(address: address, key: "0123456789abcdef").get()
    #expect(code.host == host && code.port == port && code.key == "0123456789abcdef")
}

@Test func manualEntryChecksTheAddressAndKey() {
    #expect(PairingCode.manual(address: "", key: "0123456789abcdef") == .failure(.missingAddress))
    #expect(PairingCode.manual(address: "1.2.3.4:0", key: "0123456789abcdef") == .failure(.badAddress))
    #expect(PairingCode.manual(address: "a b", key: "0123456789abcdef") == .failure(.badAddress))
    #expect(PairingCode.manual(address: "https://1.2.3.4", key: "0123456789abcdef") == .failure(.badAddress))
    #expect(PairingCode.manual(address: "1.2.3.4", key: " ") == .failure(.missingKey))
    #expect(PairingCode.manual(address: "1.2.3.4", key: "short") == .failure(.badKey))
}

// MARK: - Hosts list

actor FakeProbe: HostProbe {
    var answers: [String: HostStatus] = [:]
    var asked: [String] = []
    func set(_ host: String, _ status: HostStatus) { answers[host] = status }
    func status(of code: PairingCode) async -> HostStatus {
        asked.append(code.host)
        return answers[code.host] ?? .offline("no answer")
    }
}

final class MemoryKeyStore: KeyStore, @unchecked Sendable {
    var stored: [String: String] = [:]
    func get(_ account: String) throws -> String? { stored[account] }
    func set(_ secret: String, for account: String) throws { stored[account] = secret }
    func delete(_ account: String) throws { stored[account] = nil }
}

let codeA = PairingCode(host: "100.64.0.1", port: 8790, key: "key-A-0123456789abcdef")
let codeB = PairingCode(host: "100.64.0.2", port: 8790, key: "key-B-0123456789abcdef")

@MainActor @Test func addedHostsPersistWithTheKeyOnlyInTheKeychain() throws {
    let defaults = scratchDefaults()
    let keys = MemoryKeyStore()
    let model = HostsModel(defaults: defaults, keys: keys, probe: FakeProbe())
    let host = try model.add(codeA)
    #expect(model.hosts.map(\.host) == ["100.64.0.1"])
    #expect(keys.stored.values.contains(codeA.key))
    // Nothing in UserDefaults holds the key.
    let plist = defaults.dictionaryRepresentation().description
    #expect(!plist.contains(codeA.key))
    // A new launch sees the same host, and the code comes back whole.
    let again = HostsModel(defaults: defaults, keys: keys, probe: FakeProbe())
    #expect(again.hosts == model.hosts)
    #expect(again.code(for: host.id) == codeA)
}

@MainActor @Test func pairingAgainWithTheSameAddressReplacesTheKey() throws {
    let keys = MemoryKeyStore()
    let model = HostsModel(defaults: scratchDefaults(), keys: keys, probe: FakeProbe())
    let first = try model.add(codeA)
    let newKey = PairingCode(host: codeA.host, port: codeA.port, key: "rotated-0123456789abcdef")
    let second = try model.add(newKey)
    #expect(second.id == first.id && model.hosts.count == 1)
    #expect(model.code(for: first.id)?.key == "rotated-0123456789abcdef")
    #expect(keys.stored.count == 1)
}

@MainActor @Test func removingAHostDeletesItsKey() throws {
    let keys = MemoryKeyStore()
    let defaults = scratchDefaults()
    let model = HostsModel(defaults: defaults, keys: keys, probe: FakeProbe())
    let a = try model.add(codeA)
    _ = try model.add(codeB)
    model.remove(a.id)
    #expect(model.hosts.map(\.host) == ["100.64.0.2"])
    #expect(!keys.stored.values.contains(codeA.key) && keys.stored.values.contains(codeB.key))
    #expect(HostsModel(defaults: defaults, keys: keys, probe: FakeProbe()).hosts.count == 1)
    #expect(model.status(of: a.id) == nil)
}

@MainActor @Test func refreshAsksEveryHost() async throws {
    let probe = FakeProbe()
    let model = HostsModel(defaults: scratchDefaults(), keys: MemoryKeyStore(), probe: probe)
    let a = try model.add(codeA)
    let b = try model.add(codeB)
    let info = try JSONDecoder().decode(HostInfo.self, from: Data(contentsOf: fixtures.appendingPathComponent("info_idle.json")))
    await probe.set(codeA.host, .online(info))
    await model.refresh()
    #expect(model.status(of: a.id) == .online(info))
    #expect(model.status(of: b.id) == .offline("no answer"))
    #expect(model.availableHosts.map(\.id) == [a.id])
}

actor SlowProbe: HostProbe {
    func status(of code: PairingCode) async -> HostStatus {
        try? await Task.sleep(for: .milliseconds(300))
        return .offline("slow")
    }
}

@MainActor @Test func aHostRemovedDuringARefreshStaysRemoved() async throws {
    let model = HostsModel(defaults: scratchDefaults(), keys: MemoryKeyStore(), probe: SlowProbe())
    let a = try model.add(codeA)
    let refreshing = Task { await model.refresh() }
    try await Task.sleep(for: .milliseconds(50))
    model.remove(a.id)
    await refreshing.value
    #expect(model.status(of: a.id) == nil)
}

@MainActor @Test func aHostWithoutItsKeyIsShownAsNeedingPairing() async throws {
    let keys = MemoryKeyStore()
    let model = HostsModel(defaults: scratchDefaults(), keys: keys, probe: FakeProbe())
    let a = try model.add(codeA)
    keys.stored.removeAll()  // e.g. the Keychain item was deleted by hand
    await model.refresh()
    #expect(model.status(of: a.id) == .badKey)
}

// MARK: - Status from recorded /info answers

@Test func statusLabels() throws {
    func info(_ name: String) throws -> HostInfo {
        try JSONDecoder().decode(HostInfo.self, from: Data(contentsOf: fixtures.appendingPathComponent(name)))
    }
    let idle = try info("info_idle.json")
    #expect(idle == HostInfo(chip: "Apple M2", memoryGB: 8, macos: "26.5.2", mlxVersion: "0.33.0",
                             busy: false, onBattery: false, maxModelGB: 6))
    #expect(HostStatus.online(idle).label == "Available")
    #expect(HostStatus.online(idle).canTakeJobs)
    let busy = HostStatus.online(try info("info_busy.json"))
    #expect(busy.label == "Busy: training another job" && !busy.canTakeJobs)
    let battery = HostStatus.online(try info("info_battery.json"))
    #expect(battery.label == "On battery: not taking jobs" && !battery.canTakeJobs)  // no only_on_power: an older engine
    // The host owner turned "only on power" off: on battery, but still taking jobs.
    let allowed = HostStatus.online(try info("info_battery_allowed.json"))
    #expect(allowed.label == "Available (on battery)" && allowed.canTakeJobs)
    // Taking jobs on battery, but below 40%. Engines before battery_low never say so.
    let low = HostStatus.online(try info("info_battery_low.json"))
    #expect(low.label == "Battery low: not taking jobs" && !low.canTakeJobs)
    #expect(try !info("info_battery_allowed.json").batteryLow)
    #expect(HostStatus.badKey.label == "Key not accepted: pair again" && !HostStatus.badKey.canTakeJobs)
    #expect(HostStatus.offline("x").label == "Offline" && !HostStatus.offline("x").canTakeJobs)
    #expect(HostStatus.checking.label == "Checking…")
}

/// Serves canned answers to `HTTPHostProbe`, keyed by path, and records the requests.
final class StubProtocol: URLProtocol, @unchecked Sendable {
    nonisolated(unsafe) static var routes: [String: (Int, Data)] = [:]
    nonisolated(unsafe) static var seen: [URLRequest] = []
    nonisolated(unsafe) static var failWith: URLError?
    static let lock = NSLock()

    override class func canInit(with request: URLRequest) -> Bool { true }
    override class func canonicalRequest(for request: URLRequest) -> URLRequest { request }
    override func startLoading() {
        let (route, failure) = Self.lock.withLock { () -> ((Int, Data)?, URLError?) in
            Self.seen.append(request)
            return (Self.routes[request.url?.path ?? ""], Self.failWith)
        }
        if let failure { client?.urlProtocol(self, didFailWithError: failure); return }
        let (status, body) = route ?? (404, Data())
        let response = HTTPURLResponse(url: request.url!, statusCode: status, httpVersion: nil, headerFields: nil)!
        client?.urlProtocol(self, didReceive: response, cacheStoragePolicy: .notAllowed)
        client?.urlProtocol(self, didLoad: body)
        client?.urlProtocolDidFinishLoading(self)
    }
    override func stopLoading() {}
}

func stubbedProbe(_ routes: [String: (Int, String)], fail: URLError? = nil) -> HTTPHostProbe {
    StubProtocol.lock.withLock {
        StubProtocol.routes = routes.mapValues { status, file in
            (status, (try? Data(contentsOf: fixtures.appendingPathComponent(file))) ?? Data())
        }
        StubProtocol.seen = []
        StubProtocol.failWith = fail
    }
    let config = URLSessionConfiguration.ephemeral
    config.protocolClasses = [StubProtocol.self]
    return HTTPHostProbe(session: URLSession(configuration: config))
}

@Suite(.serialized) struct HTTPProbeTests {
    @Test func anIdleHostIsOnlineAndTheKeyGoesOnlyToInfo() async throws {
        let probe = stubbedProbe(["/v1/health": (200, "health.json"), "/v1/info": (200, "info_idle.json")])
        guard case .online(let info) = await probe.status(of: codeA) else { Issue.record("not online"); return }
        #expect(info.chip == "Apple M2" && info.maxModelGB == 6)
        let seen = StubProtocol.lock.withLock { StubProtocol.seen }
        #expect(seen.map { $0.url?.absoluteString } == ["http://100.64.0.1:8790/v1/health", "http://100.64.0.1:8790/v1/info"])
        #expect(seen[0].value(forHTTPHeaderField: "Authorization") == nil)
        #expect(seen[1].value(forHTTPHeaderField: "Authorization") == "Bearer \(codeA.key)")
    }

    @Test func busyAndBatteryComeFromInfo() async {
        let busy = stubbedProbe(["/v1/health": (200, "health.json"), "/v1/info": (200, "info_busy.json")])
        #expect(await busy.status(of: codeA).label == "Busy: training another job")
        let battery = stubbedProbe(["/v1/health": (200, "health.json"), "/v1/info": (200, "info_battery.json")])
        #expect(await battery.status(of: codeA).label == "On battery: not taking jobs")
    }

    @Test func aWrongKeyIsBadKey() async {
        let probe = stubbedProbe(["/v1/health": (200, "health.json"), "/v1/info": (401, "error_unauthorized.json")])
        #expect(await probe.status(of: codeA) == .badKey)
    }

    @Test func noAnswerIsOfflineWithAReason() async {
        let probe = stubbedProbe([:], fail: URLError(.timedOut))
        guard case .offline(let why) = await probe.status(of: codeA) else { Issue.record("not offline"); return }
        #expect(why.contains("100.64.0.1"))
        #expect(StubProtocol.lock.withLock { StubProtocol.seen.count } == 1)  // /info isn't tried
    }

    @Test func somethingElseOnThatPortIsOffline() async {
        // Something on that port answers 200, but not like PostLab's /health.
        let notUs = stubbedProbe(["/v1/health": (200, "info_idle.json"), "/v1/info": (200, "info_idle.json")])
        guard case .offline = await notUs.status(of: codeA) else { Issue.record("not offline"); return }
        let broken = stubbedProbe(["/v1/health": (200, "health.json"), "/v1/info": (500, "health.json")])
        guard case .offline(let why) = await broken.status(of: codeA) else { Issue.record("not offline"); return }
        #expect(why.contains("500"))
    }
}
