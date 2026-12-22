import Foundation
import Testing
@testable import PostLabCore

// MARK: - Pairing codes, as Add host reads them (SPEC-network; shared with Python)

private struct CodeCases: Decodable {
    struct Good: Decodable { let code, id, key: String }
    struct Bad: Decodable { let code, problem: String }
    let text: Good
    let good: [Good]
    let bad: [Bad]

    static func load() throws -> CodeCases {
        let file = URL(fileURLWithPath: #filePath).deletingLastPathComponent().deletingLastPathComponent()
            .deletingLastPathComponent().deletingLastPathComponent()
            .appendingPathComponent("spec/fixtures/pairing_codes.json")
        return try JSONDecoder().decode(CodeCases.self, from: Data(contentsOf: file))
    }
}

@Test func goodCodesAreRead() throws {
    let cases = try CodeCases.load()
    #expect(cases.good.count >= 3)
    for c in cases.good {
        #expect(PairingCode.check(c.code) == .success(PairingCode(endpointID: c.id, key: c.key)), "\(c.code)")
    }
    #expect(PairingCode(endpointID: cases.text.id, key: cases.text.key).text == cases.text.code)
}

@Test func badCodesSayWhatIsWrong() throws {
    let cases = try CodeCases.load()
    var seen: Set<PairingProblem> = []
    for c in cases.bad {
        let problem = try #require(PairingProblem(rawValue: c.problem), "\(c.problem)")
        #expect(PairingCode.check(c.code) == .failure(problem), "\(c.code)")
        #expect(PairingCode.parse(c.code) == nil)
        seen.insert(problem)
    }
    #expect(seen == Set(PairingProblem.allCases))
}

@Test func everyProblemHasAPlainMessage() {
    for p in PairingProblem.allCases {
        #expect(p.message.count > 20 && p.message.hasSuffix("."))
        #expect(!p.message.contains("nil") && !p.message.contains("URL") && !p.message.contains("endpoint"))
    }
    #expect(PairingProblem.notAPairingCode.message.contains("postlab://pair"))
    #expect(PairingProblem.olderPostLab.message.contains("Update PostLab on the other Mac"))
}

// MARK: - Hosts list

actor FakeProbe: HostProbe {
    var answers: [String: HostStatus] = [:]
    func set(_ id: String, _ status: HostStatus) { answers[id] = status }
    func status(of host: HostConnection) async -> HostStatus { answers[host.endpointID] ?? .offline("no answer") }
}

/// Gives every host it's asked to keep a port, unless told not to.
@MainActor final class FakeLinks: HostLinking {
    var kept: Set<String> = []
    var ports: [String: Int] = [:]
    var paths: [String: HostPath] = [:]
    var opens = true
    var problem: String?
    func keep(_ ids: Set<String>) {
        kept = ids
        guard opens else { return }
        for id in ids.sorted() where ports[id] == nil { ports[id] = 50_001 + ports.count }
    }
    func port(for id: String) -> Int? { ports[id] }
    func path(for id: String) -> HostPath? { paths[id] }
}

@MainActor
func makeHosts(_ defaults: UserDefaults = scratchDefaults(), keys: KeyStore = MemoryKeyStore(),
               links: FakeLinks = FakeLinks(), probe: HostProbe = FakeProbe()) -> HostsModel {
    let model = HostsModel(defaults: defaults, keys: keys, links: links, probe: probe)
    model.connect()
    return model
}

func hostInfo(_ name: String = "info_idle.json") throws -> HostInfo {
    try JSONDecoder().decode(HostInfo.self, from: Data(contentsOf: fixtures.appendingPathComponent(name)))
}

final class MemoryKeyStore: KeyStore, @unchecked Sendable {
    var stored: [String: String] = [:]
    func get(_ account: String) throws -> String? { stored[account] }
    func set(_ secret: String, for account: String) throws { stored[account] = secret }
    func delete(_ account: String) throws { stored[account] = nil }
}

let codeA = PairingCode(endpointID: String(repeating: "a", count: 64), key: "key-A-0123456789abcdef")
let codeB = PairingCode(endpointID: String(repeating: "b", count: 64), key: "key-B-0123456789abcdef")

@MainActor @Test func addedHostsPersistWithTheKeyOnlyInTheKeychain() throws {
    let defaults = scratchDefaults()
    let keys = MemoryKeyStore()
    let model = makeHosts(defaults, keys: keys)
    let host = try model.add(codeA, name: "Studio")
    #expect(model.hosts.map(\.endpointID) == [codeA.endpointID])
    #expect(keys.stored.values.contains(codeA.key))
    // Nothing in UserDefaults holds the key.
    let saved = try #require(defaults.data(forKey: "rent.hosts"))
    #expect(!String(decoding: saved, as: UTF8.self).contains(codeA.key))
    // A new launch sees the same host, and can reach it.
    let again = makeHosts(defaults, keys: keys)
    #expect(again.hosts == model.hosts && again.hosts.first?.name == "Studio")
    #expect(again.connection(to: host.id) == HostConnection(endpointID: codeA.endpointID, port: 50_001, key: codeA.key))
    #expect(again.connection(to: host.id)?.baseURL.absoluteString == "http://127.0.0.1:50001")
}

@MainActor @Test func pairingAgainWithTheSameMacReplacesTheKey() throws {
    let keys = MemoryKeyStore()
    let model = makeHosts(keys: keys)
    let first = try model.add(codeA, name: "Studio")
    let second = try model.add(PairingCode(endpointID: codeA.endpointID, key: "rotated-0123456789abcdef"))
    #expect(second.id == first.id && model.hosts.count == 1 && model.hosts[0].name == "Studio")
    #expect(model.connection(to: first.id)?.key == "rotated-0123456789abcdef")
    #expect(keys.stored.count == 1)
}

@MainActor @Test func removingAHostDeletesItsKeyAndItsLink() throws {
    let keys = MemoryKeyStore()
    let defaults = scratchDefaults()
    let links = FakeLinks()
    let model = makeHosts(defaults, keys: keys, links: links)
    let a = try model.add(codeA)
    _ = try model.add(codeB)
    #expect(links.kept == [codeA.endpointID, codeB.endpointID])
    model.remove(a.id)
    #expect(links.kept == [codeB.endpointID])
    #expect(model.hosts.map(\.endpointID) == [codeB.endpointID])
    #expect(!keys.stored.values.contains(codeA.key) && keys.stored.values.contains(codeB.key))
    #expect(makeHosts(defaults, keys: keys).hosts.count == 1)
    #expect(model.status(of: a.id) == nil)
}

@MainActor @Test func nothingIsLinkedBeforeConnect() throws {
    // PostLab's Python may still be installing: hosts are listed, but no helper starts.
    let links = FakeLinks()
    let model = HostsModel(defaults: scratchDefaults(), keys: MemoryKeyStore(), links: links, probe: FakeProbe())
    let a = try model.add(codeA)
    #expect(links.kept.isEmpty && model.connection(to: a.id) == nil)
    model.connect()
    #expect(links.kept == [codeA.endpointID] && model.connection(to: a.id) != nil)
}

@MainActor @Test func refreshAsksEveryHost() async throws {
    let probe = FakeProbe()
    let model = makeHosts(probe: probe)
    let a = try model.add(codeA)
    let b = try model.add(codeB)
    let info = try hostInfo()
    await probe.set(codeA.endpointID, .online(info))
    await model.refresh()
    #expect(model.status(of: a.id) == .online(info))
    #expect(model.status(of: b.id) == .offline("no answer"))
    #expect(model.availableHosts.map(\.id) == [a.id])
}

@MainActor @Test func aHostWithoutItsLinkYetIsStillBeingChecked() async throws {
    let links = FakeLinks()
    links.opens = false
    let model = makeHosts(links: links)
    let a = try model.add(codeA)
    await model.refresh()
    #expect(model.status(of: a.id) == .checking)
    links.problem = "The connection helper stopped."
    await model.refresh()
    #expect(model.status(of: a.id) == .offline("The connection helper stopped."))
}

// MARK: - Names (SPEC-network: hosts were listed by address until 0.3)

@MainActor @Test func aHostIsNamedAfterItsChipOnceItAnswers() async throws {
    let probe = FakeProbe()
    let defaults = scratchDefaults()
    let model = makeHosts(defaults, probe: probe)
    let a = try model.add(codeA)
    #expect(a.displayName == "New host")
    await probe.set(codeA.endpointID, .online(try hostInfo()))
    await model.refresh()
    #expect(model.hosts[0].displayName == "Apple M2, 8 GB")
    #expect(makeHosts(defaults).hosts[0].displayName == "Apple M2, 8 GB")  // kept while it's offline
    // Two alike can still be told apart.
    _ = try model.add(codeB)
    await probe.set(codeB.endpointID, .online(try hostInfo()))
    await model.refresh()
    #expect(model.hosts.map(\.displayName) == ["Apple M2, 8 GB", "Apple M2, 8 GB (2)"])
}

@MainActor @Test func aHostCanBeNamedAndRenamed() async throws {
    let probe = FakeProbe()
    await probe.set(codeA.endpointID, .online(try hostInfo()))
    let defaults = scratchDefaults()
    let model = makeHosts(defaults, probe: probe)
    let a = try model.add(codeA, name: "  Studio \n")
    await model.refresh()
    #expect(model.hosts[0].displayName == "Studio")  // a name given by hand is never overwritten
    model.rename(a.id, to: "Attic")
    #expect(makeHosts(defaults).hosts[0].displayName == "Attic")
    model.rename(a.id, to: "   ")  // cleared: back to the chip and memory at the next answer
    await model.refresh()
    #expect(model.hosts[0].displayName == "Apple M2, 8 GB")
}

// MARK: - Hosts paired in 0.2

private let oldHostID = UUID()

/// What 0.2 saved: an address, no endpoint ID.
private func defaultsFrom02() -> UserDefaults {
    let defaults = scratchDefaults()
    defaults.set(Data(#"[{"id":"\#(oldHostID.uuidString)","host":"192.168.1.20","port":8790,"addedAt":787000000}]"#.utf8),
                 forKey: "rent.hosts")
    return defaults
}

@MainActor @Test func aHostFrom02StaysListedAndItsKeyIsKept() async throws {
    let keys = MemoryKeyStore()
    keys.stored["rent-host-\(oldHostID.uuidString)"] = "old-key-0123456789abcdef"
    let links = FakeLinks()
    let model = makeHosts(defaultsFrom02(), keys: keys, links: links)
    await model.refresh()
    #expect(model.hosts.map(\.displayName) == ["192.168.1.20:8790"])
    #expect(model.status(of: oldHostID) == .pairAgain)
    #expect(HostStatus.pairAgain.label == "Pair again" && !HostStatus.pairAgain.canTakeJobs)
    #expect(links.kept.isEmpty && model.connection(to: oldHostID) == nil)
    #expect(keys.stored.count == 1)
}

@MainActor @Test func pairingAnOldHostAgainKeepsItsPlace() async throws {
    let keys = MemoryKeyStore()
    keys.stored["rent-host-\(oldHostID.uuidString)"] = "old-key-0123456789abcdef"
    let defaults = defaultsFrom02()
    let probe = FakeProbe()
    await probe.set(codeB.endpointID, .online(try hostInfo()))
    let model = makeHosts(defaults, keys: keys, probe: probe)
    _ = try model.add(codeA)
    let paired = try model.add(codeB, replacing: oldHostID)
    #expect(paired.id == oldHostID && model.hosts.map(\.id).first == oldHostID && model.hosts.count == 2)
    #expect(model.connection(to: oldHostID)?.key == codeB.key)
    await model.refresh()
    #expect(model.hosts[0].displayName == "Apple M2, 8 GB")  // not its old address
    // The code turns out to be for a Mac that's already listed: one entry is left, not two.
    let other = makeHosts(defaultsFrom02(), keys: MemoryKeyStore())
    let a = try other.add(codeA)
    #expect(try other.add(codeA, replacing: oldHostID).id == a.id)
    #expect(other.hosts.map(\.id) == [a.id])
}

actor SlowProbe: HostProbe {
    func status(of host: HostConnection) async -> HostStatus {
        try? await Task.sleep(for: .milliseconds(300))
        return .offline("slow")
    }
}

@MainActor @Test func aHostRemovedDuringARefreshStaysRemoved() async throws {
    let model = makeHosts(probe: SlowProbe())
    let a = try model.add(codeA)
    let refreshing = Task { await model.refresh() }
    try await Task.sleep(for: .milliseconds(50))
    model.remove(a.id)
    await refreshing.value
    #expect(model.status(of: a.id) == nil)
}

@MainActor @Test func aHostWithoutItsKeyIsShownAsNeedingPairing() async throws {
    let keys = MemoryKeyStore()
    let model = makeHosts(keys: keys)
    let a = try model.add(codeA)
    keys.stored.removeAll()  // e.g. the Keychain item was deleted by hand
    await model.refresh()
    #expect(model.status(of: a.id) == .badKey)
}

// MARK: - Status from recorded /info answers

@Test func statusLabels() throws {
    let info = { (name: String) in try hostInfo(name) }
    let idle = try info("info_idle.json")
    #expect(idle == HostInfo(chip: "Apple M2", memoryGB: 8, macos: "26.5.2", mlxVersion: "0.33.0",
                             busy: false, onBattery: false, maxModelGB: 6))
    #expect(HostStatus.online(idle).label == "Available")
    #expect(HostStatus.online(idle).canTakeJobs)
    let busy = HostStatus.online(try info("info_busy.json"))
    #expect(busy.label == "Busy with a job" && !busy.canTakeJobs)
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

private let hostA = HostConnection(endpointID: codeA.endpointID, port: 50_001, key: codeA.key)

@Suite(.serialized) struct HTTPProbeTests {
    @Test func anIdleHostIsOnlineAndTheKeyGoesOnlyToInfo() async throws {
        let probe = stubbedProbe(["/v1/health": (200, "health.json"), "/v1/info": (200, "info_idle.json")])
        guard case .online(let info) = await probe.status(of: hostA) else { Issue.record("not online"); return }
        #expect(info.chip == "Apple M2" && info.maxModelGB == 6)
        let seen = StubProtocol.lock.withLock { StubProtocol.seen }
        #expect(seen.map { $0.url?.absoluteString } == ["http://127.0.0.1:50001/v1/health", "http://127.0.0.1:50001/v1/info"])
        #expect(seen[0].value(forHTTPHeaderField: "Authorization") == nil)
        #expect(seen[1].value(forHTTPHeaderField: "Authorization") == "Bearer \(hostA.key)")
    }

    @Test func busyAndBatteryComeFromInfo() async {
        let busy = stubbedProbe(["/v1/health": (200, "health.json"), "/v1/info": (200, "info_busy.json")])
        #expect(await busy.status(of: hostA).label == "Busy with a job")
        let battery = stubbedProbe(["/v1/health": (200, "health.json"), "/v1/info": (200, "info_battery.json")])
        #expect(await battery.status(of: hostA).label == "On battery: not taking jobs")
    }

    @Test func aWrongKeyIsBadKey() async {
        let probe = stubbedProbe(["/v1/health": (200, "health.json"), "/v1/info": (401, "error_unauthorized.json")])
        #expect(await probe.status(of: hostA) == .badKey)
    }

    @Test func noAnswerIsOfflineWithAReason() async {
        let probe = stubbedProbe([:], fail: URLError(.timedOut))
        guard case .offline(let why) = await probe.status(of: hostA) else { Issue.record("not offline"); return }
        #expect(why.contains("Share this Mac") && !why.contains("127.0.0.1"))
        #expect(StubProtocol.lock.withLock { StubProtocol.seen.count } == 1)  // /info isn't tried
    }

    @Test func somethingElseOnThatPortIsOffline() async {
        // Something on that port answers 200, but not like PostLab's /health.
        let notUs = stubbedProbe(["/v1/health": (200, "info_idle.json"), "/v1/info": (200, "info_idle.json")])
        guard case .offline = await notUs.status(of: hostA) else { Issue.record("not offline"); return }
        let broken = stubbedProbe(["/v1/health": (200, "health.json"), "/v1/info": (500, "health.json")])
        guard case .offline(let why) = await broken.status(of: hostA) else { Issue.record("not offline"); return }
        #expect(why.contains("500"))
    }
}
