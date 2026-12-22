import Foundation
import Observation

/// Where the host side keeps its key: the Keychain in the app, memory in tests.
public protocol KeyStore {
    func get(_ account: String) throws -> String?
    func set(_ secret: String, for account: String) throws
    func delete(_ account: String) throws
}

extension Keychain: KeyStore {}

/// Why the host side ended a session; the engine tells the renter (SPEC-engine: DELETE).
public enum StopReason: String, Sendable, Equatable {
    case stoppedByHost = "stopped_by_host"
    case onBattery = "on_battery"
    case lowBattery = "low_battery"
}

/// The calls the host side makes to its own engine.
public protocol EngineClient: Sendable {
    func deleteSession(_ session: String, key: String, port: Int, reason: StopReason) async throws
}

/// Talks to the engine on 127.0.0.1, which it always listens on.
public struct LocalEngineClient: EngineClient {
    public struct Failure: Error, Equatable { public let status: Int }

    public init() {}

    public func deleteSession(_ session: String, key: String, port: Int, reason: StopReason) async throws {
        guard let request = Self.stopRequest(session: session, key: key, port: port, reason: reason)
        else { return }
        let (_, response) = try await URLSession(configuration: .ephemeral).data(for: request)
        let status = (response as? HTTPURLResponse)?.statusCode ?? 0
        // 404/410: the session had already ended, which is what we wanted.
        guard (200..<300).contains(status) || status == 404 || status == 410 else {
            throw Failure(status: status)
        }
    }

    /// The reason makes the engine answer the renter's next call with `410 stopped_by_host` or
    /// `503 on_battery`/`low_battery`, instead of a 404 its auto-resume would treat as a lost session.
    static func stopRequest(session: String, key: String, port: Int, reason: StopReason) -> URLRequest? {
        // Engine ids look like `s_1a2b3c`; anything else could reach another path, so refuse it.
        guard !session.isEmpty, session.unicodeScalars.allSatisfy(PairingCode.keyCharacters.contains),
              let url = URL(string: "http://127.0.0.1:\(port)/v1/sessions/\(session)?reason=\(reason.rawValue)")
        else { return nil }
        // The engine answers once the step in flight is done (queued calls fail right away),
        // which on a big model can take a while. It's loopback, so a long timeout costs nothing.
        var request = URLRequest(url: url, timeoutInterval: 120)
        request.httpMethod = "DELETE"
        request.setValue("Bearer \(key)", forHTTPHeaderField: "Authorization")
        return request
    }
}

/// Sharing this Mac (SPEC-app-host): the "Share this Mac" switch runs the engine, and the engine's
/// log lines say what job, if any, is running.
@MainActor @Observable
public final class HostModel {
    public nonisolated static let port = 8790
    static let keyAccount = "host-key"
    /// The secret half of this Mac's endpoint ID. Kept for good, so codes work on any network.
    static let identityAccount = "host-identity"

    public enum Status: Equatable, Sendable {
        case off, starting, available, training
        /// Hosting, but on battery with "Only on power adapter" on: the engine refuses jobs.
        case paused
        /// Hosting on battery with it off, but below 40%: the engine refuses jobs.
        case lowBattery
        case error(String)
    }

    /// Whether a friend can reach this Mac, while it's shared.
    public enum Reach: Equatable, Sendable { case connecting, reachable, offline }

    private enum Engine: Equatable {
        case off, starting, running
        case error(String)
    }

    public struct Job: Equatable, Sendable {
        public let sessionID: String
        public var baseModel: String
        public let startedAt: Date
        public var step = 0
        public var tokens = 0
        public var loss: Double?
        public var memoryGB: Double = 0
        /// When the last step finished (or the job started): a quiet job may be done but unfinished.
        public var lastActivity = Date()
    }

    private var engine: Engine = .off
    public var status: Status {
        switch engine {
        case .off: .off
        case .starting: .starting
        case .error(let message): .error(message)
        case .running:
            if job != nil { .training } else if pausedForBattery { .paused }
            else if batteryLowForNewJobs { .lowBattery } else { .available }
        }
    }
    public private(set) var job: Job? {
        didSet { job == nil ? sleep.end() : sleep.begin() }  // awake for exactly a job's life
    }
    public private(set) var powerState: PowerState
    public private(set) var batteryPercent: Int?
    /// The job a battery stop was sent for, so it's sent once per unplug or low battery.
    private var batteryStopSent: String?
    private var pausedForBattery: Bool { settings.onlyOnPower && powerState == .battery }
    /// Taking jobs on battery ("Only on power adapter" off) stops a job at 30% and takes new
    /// ones from 40% (the engine's own check, SPEC-engine: Power), so one doesn't start only
    /// to stop minutes later.
    public nonisolated static let stopAtPercent = 30
    public nonisolated static let startFromPercent = 40
    /// The charge while taking jobs on battery; nil on power, or with "Only on power adapter" on.
    private var chargeTakingJobsOnBattery: Int? {
        settings.onlyOnPower || powerState != .battery ? nil : batteryPercent
    }
    private var batteryLowForNewJobs: Bool { (chargeTakingJobsOnBattery ?? 100) < Self.startFromPercent }
    private var batteryLowForRunningJob: Bool { (chargeTakingJobsOnBattery ?? 100) <= Self.stopAtPercent }
    /// "Keep the lid open…", shown once, the first time hosting is turned on on a MacBook.
    public private(set) var showLidNotice = false
    /// Settings changed during a job: applied (engine restart) once the job ends.
    public private(set) var settingsPending = false
    /// The engine's port once it's ready.
    public private(set) var port: Int?
    /// Nil while not sharing.
    public private(set) var reach: Reach?
    private var endpointID: String?
    /// A problem that didn't stop the engine, e.g. Stop job failing.
    public private(set) var notice: String?
    public var isAvailable: Bool { engine == .starting || engine == .running }

    /// Only while the engine is up. It works from any network until **New key…**.
    public var pairingCode: PairingCode? {
        guard port != nil, let endpointID, let key = currentKey else { return nil }
        return PairingCode(endpointID: endpointID, key: key)
    }

    private let runner: ProcessRunner
    private let makeCommand: @Sendable (String, [String]) -> Command
    private let keys: KeyStore
    private let settings: HostSettings
    private let runDirectory: URL
    private let memoryGB: Double
    private let client: EngineClient
    private let power: PowerSource
    private let sleep: SleepBlocker
    /// How long "Connecting…" lasts before it's called no internet: changing networks takes a moment.
    private let offlineAfter: Duration
    private var offlineTimer: Task<Void, Never>?
    private var currentKey: String?
    /// The settings flags the running engine got, to tell whether a change needs a restart.
    private var launchedWith: [String]?
    private var enginePID: Int32?
    private var engineTask: Task<Void, Never>?
    /// Bumped on every start and stop, so lines from an engine we've let go of are ignored.
    private var generation = 0
    /// Toggles, restarts and new keys run one after another, never interleaved.
    private var transition: Task<Void, Never>?

    public init(runner: ProcessRunner, makeCommand: @escaping @Sendable (String, [String]) -> Command,
                keys: KeyStore, settings: HostSettings, runDirectory: URL, memoryGB: Double,
                client: EngineClient = LocalEngineClient(),
                power: PowerSource, sleep: SleepBlocker, offlineAfter: Duration = .seconds(15)) {
        self.runner = runner
        self.makeCommand = makeCommand
        self.keys = keys
        self.settings = settings
        self.runDirectory = runDirectory
        self.memoryGB = memoryGB
        self.client = client
        self.power = power
        self.sleep = sleep
        self.offlineAfter = offlineAfter
        powerState = power.state
        batteryPercent = power.batteryPercent
        power.watch { [weak self] state in self?.powerChanged(state) }
    }

    public func setAvailable(_ on: Bool) {
        if on, power.hasBattery, !settings.lidNoticeShown { showLidNotice = true }
        enqueue { model in
            if on { model.launch() } else { await model.shutdown() }
        }
    }

    /// Rotates the key; a running engine restarts with it, and renters must pair again.
    public func newKey() async {
        await enqueue { model in
            let wasOn = model.engineTask != nil
            if wasOn { await model.shutdown() }
            do {
                try model.keys.set(KeyFile.generate(), for: Self.keyAccount)
            } catch {
                model.engine = .error("Couldn't save the new key in the Keychain: \(error)")
                return
            }
            if wasOn { model.launch() }
        }.value
    }

    public func dismissLidNotice() {
        showLidNotice = false
        settings.lidNoticeShown = true
    }

    /// Call after changing `HostSettings`: they reach the engine only as flags at start, so
    /// an idle engine restarts now, and a busy one once its job ends.
    public func applySettings() {
        guard let launchedWith, launchedWith != engineArguments() else {
            settingsPending = false  // off (the next start reads them), or nothing changed
            return
        }
        if job != nil {
            settingsPending = true
        } else {
            restart()
        }
    }

    /// Ends the renter's session; they see an error. The engine keeps running.
    public func stopJob() async {
        guard let job else { return }
        await endSession(job.sessionID, reason: .stoppedByHost)
    }

    private func restart() {
        settingsPending = false
        enqueue { model in
            guard model.engineTask != nil else { return }  // off: the next start reads them
            await model.shutdown()
            model.launch()
        }
    }

    private func powerChanged(_ state: PowerState) {
        powerState = state
        batteryPercent = power.batteryPercent
        // Unplugged, or down to 30%, mid-job: the engine finishes the current step, then the
        // session ends. Once while it lasts, however many notifications follow; plugging in
        // and out again sends it again (in case the first one failed).
        guard let job else { return }
        guard let reason: StopReason = pausedForBattery ? .onBattery
                : batteryLowForRunningJob ? .lowBattery : nil
        else { batteryStopSent = nil; return }
        guard batteryStopSent != job.sessionID else { return }
        batteryStopSent = job.sessionID
        Task { await endSession(job.sessionID, reason: reason) }
    }

    /// The memory cap handed to the engine, in GB.
    public var memoryCapGB: Double { (memoryGB * Double(settings.memoryCapPercent) / 100 * 10).rounded() / 10 }

    @discardableResult
    private func enqueue(_ work: @escaping @MainActor (HostModel) async -> Void) -> Task<Void, Never> {
        let previous = transition
        let task = Task { [weak self] in
            await previous?.value
            guard let self else { return }
            await work(self)
        }
        transition = task
        return task
    }

    private func launch() {
        guard engineTask == nil else { return }
        generation += 1
        let gen = generation
        job = nil
        port = nil
        forgetNetwork()
        notice = nil
        settingsPending = false
        engine = .starting
        let key: String
        let keyFile: URL, identityFile: URL
        do {
            key = try loadOrCreate(Self.keyAccount)
            let identity = try loadOrCreate(Self.identityAccount)
            keyFile = try KeyFile.write(key, in: runDirectory)
            identityFile = try KeyFile.write(identity, in: runDirectory)
        } catch {
            engine = .error("Couldn't prepare the host key: \(error.localizedDescription)")
            return
        }
        currentKey = key
        let flags = engineArguments()
        launchedWith = flags
        var command = makeCommand("postlab.engine", ["--key-file", keyFile.path, "--identity-file", identityFile.path] + flags)
        command.deleteAfterExit += [keyFile, identityFile]
        let lines = runner.lines(command) { [weak self] pid in
            MainActor.assumeIsolated { self?.enginePID = pid }
        }
        engineTask = Task { [weak self] in
            do {
                for try await line in lines {
                    guard let self, gen == self.generation else { continue }
                    if let event = EngineEvent.parse(line) { self.apply(event) }
                }
                self?.engineEnded(gen, "The engine stopped unexpectedly.")
            } catch let ProcessFailure.exited(code, tail) {
                // The full stderr is in the engine's log file; its last line says what went wrong.
                let last = tail.split(whereSeparator: \.isNewline).last { !$0.allSatisfy(\.isWhitespace) }
                let detail = last.map { ": " + $0.trimmingCharacters(in: .whitespaces).prefix(200) } ?? "."
                self?.engineEnded(gen, "The engine stopped (exit code \(code))\(detail)")
            } catch {
                self?.engineEnded(gen, "The engine couldn't start: \(error)")
            }
        }
    }

    /// Ends any session, then stops the engine and waits for it to exit (it holds the port).
    private func shutdown() async {
        guard engineTask != nil else {
            if case .error = engine { engine = .off }
            return
        }
        if let job { await endSession(job.sessionID, reason: .stoppedByHost) }
        generation += 1
        engineTask?.cancel()
        engineTask = nil
        if let pid = enginePID {
            let deadline = ContinuousClock.now + .seconds(10)
            while runner.runningPIDs.contains(pid), ContinuousClock.now < deadline {
                try? await Task.sleep(for: .milliseconds(20))
            }
        }
        enginePID = nil
        launchedWith = nil
        job = nil
        port = nil
        forgetNetwork()
        engine = .off
    }

    private func endSession(_ session: String, reason: StopReason) async {
        guard let port, let key = currentKey else { return }
        do {
            try await client.deleteSession(session, key: key, port: port, reason: reason)
        } catch {
            notice = "Couldn't stop the job: \(error.localizedDescription)"
        }
    }

    private func engineEnded(_ gen: Int, _ message: String) {
        guard gen == generation else { return }
        engineTask = nil
        enginePID = nil
        launchedWith = nil
        job = nil
        port = nil
        forgetNetwork()
        engine = .error(message)
    }

    private func apply(_ event: EngineEvent) {
        switch event {
        case .ready(let p):
            port = p
            engine = .running
            setOnline(false)  // until the engine says otherwise
        case .network(let id, let online):
            endpointID = id
            setOnline(online)
        case .sessionStarted(let session, let model):
            job = Job(sessionID: session, baseModel: model, startedAt: Date())
            notice = nil
        case .trainStep(let session, let step, let tokens, let loss, let memory):
            if job?.sessionID != session { job = Job(sessionID: session, baseModel: "", startedAt: Date()) }
            job?.step = step
            job?.tokens = tokens
            job?.loss = loss
            job?.memoryGB = memory
            job?.lastActivity = Date()
        case .sessionEnded(let session):
            guard job?.sessionID == session else { return }
            job = nil
            notice = nil  // a "Couldn't stop the job" is moot once it's gone
            if settingsPending { restart() }
        }
    }

    private func engineArguments() -> [String] {
        var args = ["--port", String(Self.port), "--max-model-gb", String(format: "%.1f", memoryCapGB)]
        if settings.onlyOnPower { args.append("--only-on-power") }
        return args
    }

    private func loadOrCreate(_ account: String) throws -> String {
        if let secret = try keys.get(account), !secret.isEmpty { return secret }
        let secret = KeyFile.generate()
        try keys.set(secret, for: account)
        return secret
    }

    private func setOnline(_ online: Bool) {
        guard !online else {
            offlineTimer?.cancel()
            offlineTimer = nil
            reach = .reachable
            return
        }
        guard reach != .offline, offlineTimer == nil else { return }
        reach = .connecting
        offlineTimer = Task { [weak self, offlineAfter] in
            try? await Task.sleep(for: offlineAfter)
            guard !Task.isCancelled, let self else { return }
            self.reach = .offline
            self.offlineTimer = nil
        }
    }

    private func forgetNetwork() {
        offlineTimer?.cancel()
        offlineTimer = nil
        reach = nil
        endpointID = nil
    }
}
