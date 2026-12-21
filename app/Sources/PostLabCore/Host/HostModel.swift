import Foundation
import Observation

/// Where Host mode keeps its key: the Keychain in the app, memory in tests.
public protocol KeyStore {
    func get(_ account: String) throws -> String?
    func set(_ secret: String, for account: String) throws
}

extension Keychain: KeyStore {}

/// The calls Host mode makes to its own engine.
public protocol EngineClient: Sendable {
    func deleteSession(_ session: String, key: String, port: Int) async throws
}

/// Talks to the engine on 127.0.0.1, which it always listens on.
public struct LocalEngineClient: EngineClient {
    public struct Failure: Error, Equatable { public let status: Int }

    public init() {}

    public func deleteSession(_ session: String, key: String, port: Int) async throws {
        guard let request = Self.stopRequest(session: session, key: key, port: port) else { return }
        let (_, response) = try await URLSession(configuration: .ephemeral).data(for: request)
        let status = (response as? HTTPURLResponse)?.statusCode ?? 0
        // 404/410: the session had already ended, which is what we wanted.
        guard (200..<300).contains(status) || status == 404 || status == 410 else {
            throw Failure(status: status)
        }
    }

    /// `reason=stopped_by_host` makes the engine answer the renter's next call with
    /// `410 stopped_by_host`, instead of a 404 its auto-resume would treat as a lost session.
    static func stopRequest(session: String, key: String, port: Int) -> URLRequest? {
        // Engine ids look like `s_1a2b3c`; anything else could reach another path, so refuse it.
        guard !session.isEmpty, session.unicodeScalars.allSatisfy(PairingCode.keyCharacters.contains),
              let url = URL(string: "http://127.0.0.1:\(port)/v1/sessions/\(session)?reason=stopped_by_host")
        else { return nil }
        var request = URLRequest(url: url, timeoutInterval: 15)
        request.httpMethod = "DELETE"
        request.setValue("Bearer \(key)", forHTTPHeaderField: "Authorization")
        return request
    }
}

/// Host mode (SPEC-app-host): the "Available for jobs" toggle runs the engine, and the engine's
/// log lines say what job, if any, is running.
@MainActor @Observable
public final class HostModel {
    public static let port = 8790
    static let keyAccount = "host-key"

    public enum Status: Equatable, Sendable {
        case off, starting, available, training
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
    }

    public private(set) var status: Status = .off
    public private(set) var job: Job?
    /// The engine's port once it's ready.
    public private(set) var port: Int?
    public private(set) var tailscaleAddress: String?
    /// A problem that didn't stop the engine, e.g. Stop job failing.
    public private(set) var notice: String?
    public var isAvailable: Bool { [.starting, .available, .training].contains(status) }

    /// Only while the engine is up and this Mac has a Tailscale address.
    public var pairingCode: PairingCode? {
        guard let ip = tailscaleAddress, let port, let key = currentKey else { return nil }
        return PairingCode(host: ip, port: port, key: key)
    }

    private let runner: ProcessRunner
    private let makeCommand: @Sendable (String, [String]) -> Command
    private let keys: KeyStore
    private let settings: HostSettings
    private let runDirectory: URL
    private let memoryGB: Double
    private let interfaces: () -> [Network.Interface]
    private let client: EngineClient
    private var currentKey: String?
    private var enginePID: Int32?
    private var engineTask: Task<Void, Never>?
    /// Bumped on every start and stop, so lines from an engine we've let go of are ignored.
    private var generation = 0
    /// Toggles, restarts and new keys run one after another, never interleaved.
    private var transition: Task<Void, Never>?

    public init(runner: ProcessRunner, makeCommand: @escaping @Sendable (String, [String]) -> Command,
                keys: KeyStore, settings: HostSettings, runDirectory: URL, memoryGB: Double,
                interfaces: @escaping () -> [Network.Interface] = Network.interfaces,
                client: EngineClient = LocalEngineClient()) {
        self.runner = runner
        self.makeCommand = makeCommand
        self.keys = keys
        self.settings = settings
        self.runDirectory = runDirectory
        self.memoryGB = memoryGB
        self.interfaces = interfaces
        self.client = client
    }

    public func setAvailable(_ on: Bool) {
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
                model.status = .error("Couldn't save the new key in the Keychain: \(error)")
                return
            }
            if wasOn { model.launch() }
        }.value
    }

    /// Ends the renter's session; they see an error. The engine keeps running.
    public func stopJob() async {
        guard let job else { return }
        await endSession(job.sessionID)
    }

    public func refreshAddress() {
        tailscaleAddress = Network.tailscaleAddress(in: interfaces())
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
        notice = nil
        status = .starting
        refreshAddress()
        let key: String
        let keyFile: URL
        do {
            key = try loadOrCreateKey()
            keyFile = try KeyFile.write(key, in: runDirectory)
        } catch {
            status = .error("Couldn't prepare the host key: \(error.localizedDescription)")
            return
        }
        currentKey = key
        var args = ["--key-file", keyFile.path, "--port", String(Self.port),
                    "--max-model-gb", String(format: "%.1f", memoryCapGB)]
        if settings.onlyOnPower { args.append("--only-on-power") }
        if settings.allowLAN { args.append("--bind-lan") }
        var command = makeCommand("postlab.engine", args)
        command.deleteAfterExit.append(keyFile)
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
            if case .error = status { status = .off }
            return
        }
        if let job { await endSession(job.sessionID) }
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
        job = nil
        port = nil
        status = .off
    }

    private func endSession(_ session: String) async {
        guard let port, let key = currentKey else { return }
        do {
            try await client.deleteSession(session, key: key, port: port)
        } catch {
            notice = "Couldn't stop the job: \(error.localizedDescription)"
        }
    }

    private func engineEnded(_ gen: Int, _ message: String) {
        guard gen == generation else { return }
        engineTask = nil
        enginePID = nil
        job = nil
        port = nil
        status = .error(message)
    }

    private func apply(_ event: EngineEvent) {
        switch event {
        case .ready(let p, _):
            port = p
            status = job == nil ? .available : .training
        case .sessionStarted(let session, let model):
            job = Job(sessionID: session, baseModel: model, startedAt: Date())
            status = .training
        case .trainStep(let session, let step, let tokens, let loss, let memory):
            if job?.sessionID != session { job = Job(sessionID: session, baseModel: "", startedAt: Date()) }
            job?.step = step
            job?.tokens = tokens
            job?.loss = loss
            job?.memoryGB = memory
            status = .training
        case .sessionEnded(let session):
            guard job?.sessionID == session else { return }
            job = nil
            status = .available
        }
    }

    private func loadOrCreateKey() throws -> String {
        if let key = try keys.get(Self.keyAccount), !key.isEmpty { return key }
        let key = KeyFile.generate()
        try keys.set(key, for: Self.keyAccount)
        return key
    }
}
