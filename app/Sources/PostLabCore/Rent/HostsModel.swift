import Foundation
import Observation

/// `GET /info` (SPEC-engine).
public struct HostInfo: Codable, Equatable, Sendable {
    public let chip: String
    public let memoryGB: Double
    public let macos: String
    public let mlxVersion: String
    public let busy: Bool
    public let onBattery: Bool
    /// The host refuses new jobs while on battery. Engines before this field always did.
    public let onlyOnPower: Bool
    /// Takes jobs on battery, but it's below 40%: new jobs get 503 low_battery.
    public let batteryLow: Bool
    public let maxModelGB: Double

    public init(chip: String, memoryGB: Double, macos: String, mlxVersion: String, busy: Bool,
                onBattery: Bool, onlyOnPower: Bool = true, batteryLow: Bool = false, maxModelGB: Double) {
        self.chip = chip
        self.memoryGB = memoryGB
        self.macos = macos
        self.mlxVersion = mlxVersion
        self.busy = busy
        self.onBattery = onBattery
        self.onlyOnPower = onlyOnPower
        self.batteryLow = batteryLow
        self.maxModelGB = maxModelGB
    }

    public init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        self.init(chip: try c.decode(String.self, forKey: .chip), memoryGB: try c.decode(Double.self, forKey: .memoryGB),
                  macos: try c.decode(String.self, forKey: .macos), mlxVersion: try c.decode(String.self, forKey: .mlxVersion),
                  busy: try c.decode(Bool.self, forKey: .busy), onBattery: try c.decode(Bool.self, forKey: .onBattery),
                  onlyOnPower: try c.decodeIfPresent(Bool.self, forKey: .onlyOnPower) ?? true,
                  batteryLow: try c.decodeIfPresent(Bool.self, forKey: .batteryLow) ?? false,
                  maxModelGB: try c.decode(Double.self, forKey: .maxModelGB))
    }

    /// On battery with "only on power" set: new jobs get 503 on_battery.
    public var pausedForBattery: Bool { onBattery && onlyOnPower }

    enum CodingKeys: String, CodingKey {
        case chip, macos, busy
        case memoryGB = "memory_gb", mlxVersion = "mlx_version", onBattery = "on_battery"
        case onlyOnPower = "only_on_power", batteryLow = "battery_low", maxModelGB = "max_model_gb"
    }
}

public enum HostStatus: Equatable, Sendable {
    case checking
    case online(HostInfo)
    case offline(String)
    /// The host answered, but not to this key (it was rotated with New key).
    case badKey
    /// Paired in 0.2, which reached hosts by address.
    case pairAgain

    public var label: String {
        switch self {
        case .checking: "Checking…"
        case .online(let info) where info.busy: "Busy with a job"
        case .online(let info) where info.pausedForBattery: "On battery: not taking jobs"
        case .online(let info) where info.batteryLow: "Battery low: not taking jobs"
        case .online(let info) where info.onBattery: "Available (on battery)"
        case .online: "Available"
        case .offline: "Offline"
        case .badKey: "Key not accepted: pair again"
        case .pairAgain: "Pair again"
        }
    }

    public var isBusy: Bool {
        if case .online(let info) = self { return info.busy }
        return false
    }

    public var canTakeJobs: Bool {
        if case .online(let info) = self { return !info.busy && !info.pausedForBattery && !info.batteryLow }
        return false
    }
}

/// A paired host as the rest of the app reaches it: a localhost port that leads there
/// (SPEC-network), and its key.
public struct HostConnection: Equatable, Sendable {
    public let endpointID: String
    public let port: Int
    public let key: String

    public init(endpointID: String, port: Int, key: String) {
        self.endpointID = endpointID
        self.port = port
        self.key = key
    }

    public var baseURL: URL { URL(string: "http://127.0.0.1:\(port)")! }
}

/// How a host is being reached right now.
public enum HostPath: String, Sendable { case direct, relay }

/// Keeps a localhost port open to each host it's told to.
@MainActor public protocol HostLinking: AnyObject {
    func keep(_ endpointIDs: Set<String>)
    /// Nil until the link is up. It stays the same while PostLab runs.
    func port(for endpointID: String) -> Int?
    func path(for endpointID: String) -> HostPath?
    /// Why there are no links, when they can't be made.
    var problem: String? { get }
}

public protocol HostProbe: Sendable {
    func status(of host: HostConnection) async -> HostStatus
}

/// `/health` (no key), then `/info` (with the key). The only HTTP the Swift app does on its
/// own (SPEC-app-rent); everything else goes through Python.
public struct HTTPHostProbe: HostProbe {
    private let session: URLSession

    public init(session: URLSession = URLSession(configuration: .ephemeral)) { self.session = session }

    private struct Health: Decodable { let ok: Bool }

    public func status(of host: HostConnection) async -> HostStatus {
        let base = host.baseURL
        do {
            let (data, response) = try await session.data(for: request(base, "/v1/health", key: nil))
            guard (response as? HTTPURLResponse)?.statusCode == 200,
                  (try? JSONDecoder().decode(Health.self, from: data))?.ok == true else {
                return .offline("The host gave an unexpected answer. Check both Macs run the same PostLab version.")
            }
        } catch {
            return .offline("Can't reach it. Is that Mac awake and online, with Share this Mac on?")
        }
        do {
            let (data, response) = try await session.data(for: request(base, "/v1/info", key: host.key))
            let status = (response as? HTTPURLResponse)?.statusCode ?? 0
            if status == 401 { return .badKey }
            guard status == 200 else { return .offline("The host answered with an error (\(status)).") }
            return .online(try JSONDecoder().decode(HostInfo.self, from: data))
        } catch {
            return .offline("The host stopped answering (\(error.localizedDescription)).")
        }
    }

    /// The first request also connects to the host, which takes a few seconds through a relay.
    private func request(_ base: URL, _ path: String, key: String?) -> URLRequest {
        var r = URLRequest(url: base.appendingPathComponent(path), timeoutInterval: 15)
        if let key { r.setValue("Bearer \(key)", forHTTPHeaderField: "Authorization") }
        return r
    }
}

/// A paired host. The key isn't here: it's in the Keychain, under `keyAccount`.
public struct SavedHost: Codable, Equatable, Identifiable, Sendable {
    public let id: UUID
    /// Nil for a host paired in 0.2.
    public internal(set) var endpointID: String?
    /// Given by the renter, or the chip and memory once the host has answered.
    public internal(set) var name: String?
    public let addedAt: Date
    /// What 0.2 saved instead of an endpoint ID, and still the only name such a host has.
    let host: String?
    let port: Int?

    init(id: UUID = UUID(), endpointID: String, name: String?, addedAt: Date = Date()) {
        self.id = id
        self.endpointID = endpointID
        self.name = name
        self.addedAt = addedAt
        host = nil
        port = nil
    }

    var keyAccount: String { "rent-host-\(id.uuidString)" }

    public var displayName: String {
        if let name { return name }
        if endpointID == nil, let host { return port.map { "\(host):\($0)" } ?? host }
        return "New host"
    }
}

/// The Hosts page (SPEC-app-rent): names and endpoint IDs in UserDefaults, keys in the Keychain.
@MainActor @Observable
public final class HostsModel {
    static let defaultsKey = "rent.hosts"

    public private(set) var hosts: [SavedHost]
    private var statuses: [UUID: HostStatus] = [:]
    private var connected = false

    @ObservationIgnored private let defaults: UserDefaults
    @ObservationIgnored private let keys: KeyStore
    @ObservationIgnored private let probe: HostProbe
    private let links: HostLinking

    public init(defaults: UserDefaults = .standard, keys: KeyStore, links: HostLinking,
                probe: HostProbe = HTTPHostProbe()) {
        self.defaults = defaults
        self.keys = keys
        self.links = links
        self.probe = probe
        hosts = defaults.data(forKey: Self.defaultsKey)
            .flatMap { try? JSONDecoder().decode([SavedHost].self, from: $0) } ?? []
    }

    /// Links to every paired host from now on. Called once PostLab's Python is installed.
    public func connect() {
        connected = true
        updateLinks()
    }

    /// Before quitting, so the helper isn't started again.
    public func disconnect() {
        connected = false
        links.keep([])
    }

    private func updateLinks() {
        if connected { links.keep(Set(hosts.compactMap(\.endpointID))) }
    }

    public func status(of id: UUID) -> HostStatus? {
        guard let host = hosts.first(where: { $0.id == id }) else { return nil }
        return host.endpointID == nil ? .pairAgain : statuses[id]
    }

    public func path(to id: UUID) -> HostPath? {
        hosts.first { $0.id == id }?.endpointID.flatMap(links.path)
    }

    /// How many hosts have a link: when it grows, there's someone new to ask.
    public var linkedCount: Int { hosts.compactMap(\.endpointID).filter { links.port(for: $0) != nil }.count }

    public func host(withEndpointID endpointID: String) -> SavedHost? { hosts.first { $0.endpointID == endpointID } }

    /// Hosts a new job can go to right now.
    public var availableHosts: [SavedHost] { hosts.filter { status(of: $0.id)?.canTakeJobs == true } }

    /// Adds the host, or gives a known one its new key (after New key on the host). `replacing`
    /// is the 0.2 entry being paired again: it keeps its place in the list.
    @discardableResult
    public func add(_ code: PairingCode, name: String? = nil, replacing oldID: UUID? = nil) throws -> SavedHost {
        let known = host(withEndpointID: code.endpointID)
        var host = known ?? SavedHost(id: oldID ?? UUID(), endpointID: code.endpointID, name: nil)
        if let name = Self.cleaned(name) { host.name = name }
        try keys.set(code.key, for: host.keyAccount)
        if let i = hosts.firstIndex(where: { $0.id == host.id }) { hosts[i] = host } else { hosts.append(host) }
        if let oldID, oldID != host.id { remove(oldID) }
        save()
        statuses[host.id] = .checking
        updateLinks()
        return host
    }

    /// An empty name goes back to the chip and memory.
    public func rename(_ id: UUID, to name: String) {
        guard let i = hosts.firstIndex(where: { $0.id == id }) else { return }
        hosts[i].name = Self.cleaned(name)
        if case .online(let info) = statuses[id] { nameAfterChip(id, info) }
        save()
    }

    public func remove(_ id: UUID) {
        guard let host = hosts.first(where: { $0.id == id }) else { return }
        try? keys.delete(host.keyAccount)
        hosts.removeAll { $0.id == id }
        statuses[id] = nil
        save()
        updateLinks()
    }

    /// The way to the host, for launching jobs; nil if its key is gone or its link isn't up.
    public func connection(to id: UUID) -> HostConnection? {
        guard let host = hosts.first(where: { $0.id == id }), let endpointID = host.endpointID,
              let port = links.port(for: endpointID), let key = key(of: host) else { return nil }
        return HostConnection(endpointID: endpointID, port: port, key: key)
    }

    private func key(of host: SavedHost) -> String? {
        (try? keys.get(host.keyAccount)).flatMap { $0.isEmpty ? nil : $0 }
    }

    /// Asks every host at once; the UI calls this every 15 seconds while it's showing.
    public func refresh() async {
        var targets: [(UUID, HostConnection)] = []
        for host in hosts where host.endpointID != nil {
            if let target = connection(to: host.id) {
                targets.append((host.id, target))
            } else if key(of: host) == nil {
                statuses[host.id] = .badKey
            } else {
                statuses[host.id] = links.problem.map(HostStatus.offline) ?? .checking
            }
        }
        await withTaskGroup(of: (UUID, HostStatus).self) { group in
            for (id, target) in targets {
                group.addTask { [probe] in (id, await probe.status(of: target)) }
            }
            for await (id, status) in group where hosts.contains(where: { $0.id == id }) {
                statuses[id] = status
                if case .online(let info) = status { nameAfterChip(id, info) }
            }
        }
    }

    private func nameAfterChip(_ id: UUID, _ info: HostInfo) {
        guard let i = hosts.firstIndex(where: { $0.id == id }), hosts[i].name == nil else { return }
        let base = "\(info.chip), \(Int(info.memoryGB.rounded())) GB"
        let taken = Set(hosts.compactMap(\.name))
        hosts[i].name = taken.contains(base)
            ? (2...).lazy.map { "\(base) (\($0))" }.first { !taken.contains($0) } : base
        save()
    }

    private static func cleaned(_ name: String?) -> String? {
        let t = name?.trimmingCharacters(in: .whitespacesAndNewlines) ?? ""
        return t.isEmpty ? nil : t
    }

    private func save() {
        defaults.set(try? JSONEncoder().encode(hosts), forKey: Self.defaultsKey)
    }
}
