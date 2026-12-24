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

public protocol HostProbe: Sendable {
    func status(of code: PairingCode) async -> HostStatus
}

/// `/health` (no key), then `/info` (with the key). The only HTTP the Swift app does on its
/// own (SPEC-app-rent); everything else goes through Python.
public struct HTTPHostProbe: HostProbe {
    private let session: URLSession

    public init(session: URLSession = URLSession(configuration: .ephemeral)) { self.session = session }

    private struct Health: Decodable { let ok: Bool }

    public func status(of code: PairingCode) async -> HostStatus {
        let base = code.baseURL
        do {
            let (data, response) = try await session.data(for: request(base, "/v1/health", key: nil))
            guard (response as? HTTPURLResponse)?.statusCode == 200,
                  (try? JSONDecoder().decode(Health.self, from: data))?.ok == true else {
                return .offline("Something other than PostLab answers at \(code.host):\(code.port).")
            }
        } catch {
            return .offline("Can't reach \(code.host):\(code.port). Is that Mac awake, with Share this Mac on?")
        }
        do {
            let (data, response) = try await session.data(for: request(base, "/v1/info", key: code.key))
            let status = (response as? HTTPURLResponse)?.statusCode ?? 0
            if status == 401 { return .badKey }
            guard status == 200 else { return .offline("The host answered with an error (\(status)).") }
            return .online(try JSONDecoder().decode(HostInfo.self, from: data))
        } catch {
            return .offline("The host stopped answering (\(error.localizedDescription)).")
        }
    }

    private func request(_ base: URL, _ path: String, key: String?) -> URLRequest {
        var r = URLRequest(url: base.appendingPathComponent(path), timeoutInterval: 5)
        if let key { r.setValue("Bearer \(key)", forHTTPHeaderField: "Authorization") }
        return r
    }
}

/// A paired host. The key isn't here: it's in the Keychain, under `keyAccount`.
public struct SavedHost: Codable, Equatable, Identifiable, Sendable {
    public let id: UUID
    public let host: String
    public let port: Int
    public let addedAt: Date

    var keyAccount: String { "rent-host-\(id.uuidString)" }
    public var address: String { "\(host):\(port)" }
}

/// The Hosts page (SPEC-app-rent): addresses in UserDefaults, keys in the Keychain.
@MainActor @Observable
public final class HostsModel {
    static let defaultsKey = "rent.hosts"

    public private(set) var hosts: [SavedHost]
    private var statuses: [UUID: HostStatus] = [:]

    @ObservationIgnored private let defaults: UserDefaults
    @ObservationIgnored private let keys: KeyStore
    @ObservationIgnored private let probe: HostProbe

    public init(defaults: UserDefaults = .standard, keys: KeyStore, probe: HostProbe = HTTPHostProbe()) {
        self.defaults = defaults
        self.keys = keys
        self.probe = probe
        hosts = defaults.data(forKey: Self.defaultsKey)
            .flatMap { try? JSONDecoder().decode([SavedHost].self, from: $0) } ?? []
    }

    public func status(of id: UUID) -> HostStatus? { statuses[id] }

    /// Hosts a new job can go to right now.
    public var availableHosts: [SavedHost] { hosts.filter { statuses[$0.id]?.canTakeJobs == true } }

    /// Adds the host, or gives a known address its new key (after New key on the host).
    @discardableResult
    public func add(_ code: PairingCode) throws -> SavedHost {
        let host = hosts.first { $0.host == code.host && $0.port == code.port }
            ?? SavedHost(id: UUID(), host: code.host, port: code.port, addedAt: Date())
        try keys.set(code.key, for: host.keyAccount)
        if !hosts.contains(host) {
            hosts.append(host)
            save()
        }
        statuses[host.id] = .checking
        return host
    }

    public func remove(_ id: UUID) {
        guard let host = hosts.first(where: { $0.id == id }) else { return }
        try? keys.delete(host.keyAccount)
        hosts.removeAll { $0.id == id }
        statuses[id] = nil
        save()
    }

    /// The full code (address and key) for launching jobs; nil if the key is gone.
    public func code(for id: UUID) -> PairingCode? {
        guard let host = hosts.first(where: { $0.id == id }),
              let key = try? keys.get(host.keyAccount), !key.isEmpty else { return nil }
        return PairingCode(host: host.host, port: host.port, key: key)
    }

    /// Asks every host at once; the UI calls this every 15 seconds while it's showing.
    public func refresh() async {
        let targets = hosts.map { ($0.id, code(for: $0.id)) }
        await withTaskGroup(of: (UUID, HostStatus).self) { group in
            for (id, code) in targets {
                group.addTask { [probe] in (id, code == nil ? .badKey : await probe.status(of: code!)) }
            }
            for await (id, status) in group where hosts.contains(where: { $0.id == id }) {
                statuses[id] = status
            }
        }
    }

    private func save() {
        defaults.set(try? JSONEncoder().encode(hosts), forKey: Self.defaultsKey)
    }
}
