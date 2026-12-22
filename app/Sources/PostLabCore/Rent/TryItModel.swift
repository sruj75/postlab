import Foundation
import Observation

/// What Try it and Finish need about a finished job: where its session is, and the key.
public struct TryItTarget: Equatable, Sendable {
    public let host: HostConnection
    public let hostName: String
    public let baseModel: String
    public let sessionID: String
    public let samplerPath: String

    public init(host: HostConnection, hostName: String, baseModel: String, sessionID: String, samplerPath: String) {
        self.host = host
        self.hostName = hostName
        self.baseModel = baseModel
        self.sessionID = sessionID
        self.samplerPath = samplerPath
    }
}

/// Try it (SPEC-app-rent): keeps `postlab.recipes.chat` running while the pane is open. Each
/// message is asked on its own, and the two answers are matched to it by `id`.
@MainActor @Observable
public final class TryItModel {
    public struct Exchange: Identifiable, Equatable, Sendable {
        public let id: Int
        public let prompt: String
        public var base: String?
        public var finetuned: String?
        public var problem: String?
        public var isWaiting: Bool { base == nil && problem == nil }
    }

    public private(set) var exchanges: [Exchange] = []
    public private(set) var isRunning = false
    /// Why the helper can't answer (it died, or said something about no request in particular).
    public private(set) var problem: String?

    public let target: TryItTarget
    @ObservationIgnored private let runner: ProcessRunner
    @ObservationIgnored private let makeCommand: @Sendable (String, [String]) -> Command
    @ObservationIgnored private let runDirectory: URL
    @ObservationIgnored private var input: ProcessInput?
    @ObservationIgnored private var pid: Int32?
    @ObservationIgnored private var nextID = 1

    public init(runner: ProcessRunner, makeCommand: @escaping @Sendable (String, [String]) -> Command,
                runDirectory: URL, target: TryItTarget) {
        self.runner = runner
        self.makeCommand = makeCommand
        self.runDirectory = runDirectory
        self.target = target
    }

    public func start() throws {
        guard !isRunning else { return }
        problem = nil
        let keyFile = try KeyFile.write(target.host.key, in: runDirectory)
        var command = makeCommand("postlab.recipes.chat", [
            "--host", target.host.baseURL.absoluteString, "--key-file", keyFile.path,
            "--sampler-path", target.samplerPath, "--base-model", target.baseModel,
        ])
        command.deleteAfterExit.append(keyFile)
        let input = ProcessInput()
        var launched: Int32?
        let lines = runner.lines(command, input: input) { launched = $0 }
        self.input = input
        pid = launched
        isRunning = true
        Task { [weak self] in
            do {
                for try await line in lines { self?.receive(line) }
            } catch let ProcessFailure.exited(code, tail) {
                let last = tail.split(whereSeparator: \.isNewline).last.map(String.init) ?? "exit code \(code)"
                self?.problem = "The chat helper stopped: \(last)"
            } catch {
                self?.problem = "The chat helper stopped: \(error)"
            }
            self?.ended()
        }
    }

    /// Asks both models. False (and nothing sent) for blank text or when the helper isn't running.
    @discardableResult
    public func send(_ text: String) -> Bool {
        let prompt = text.trimmingCharacters(in: .whitespacesAndNewlines)
        guard isRunning, !prompt.isEmpty, let input else { return false }
        let id = addExchange(prompt)
        let request = Request(id: id, messages: [.init(role: "user", content: prompt)])
        guard let data = try? Self.encoder.encode(request), input.send(String(decoding: data, as: UTF8.self))
        else {
            mark(id, problem: "Couldn't reach the chat helper.")
            return false
        }
        return true
    }

    /// Closing the pane: end of input, so the helper exits; SIGTERM as a backstop.
    public func stop() {
        input?.close()
        if let pid { runner.stop(pid: pid) }
    }

    // MARK: - Internals (tested directly)

    func addExchange(_ prompt: String) -> Int {
        let id = nextID
        nextID += 1
        exchanges.append(Exchange(id: id, prompt: prompt))
        return id
    }

    /// One answer line from the helper; lines for no known request are ignored.
    func receive(_ line: String) {
        guard let answer = try? JSONDecoder().decode(Answer.self, from: Data(line.utf8)) else { return }
        let plain = answer.error.map { ErrorText.message(code: $0.code, detail: $0.message) }
        guard let id = answer.id else {
            if let plain { problem = plain }
            return
        }
        guard let i = exchanges.firstIndex(where: { $0.id == id }) else { return }
        if let plain {
            exchanges[i].problem = plain
        } else {
            exchanges[i].base = answer.base ?? ""
            exchanges[i].finetuned = answer.finetuned ?? ""
        }
    }

    private func mark(_ id: Int, problem: String) {
        if let i = exchanges.firstIndex(where: { $0.id == id }) { exchanges[i].problem = problem }
    }

    private func ended() {
        isRunning = false
        input = nil
        pid = nil
        for i in exchanges.indices where exchanges[i].isWaiting {
            exchanges[i].problem = problem ?? "The chat helper stopped before answering."
        }
    }

    private struct Request: Encodable {
        struct Message: Encodable { let role, content: String }
        let id: Int
        let messages: [Message]
    }

    private struct Answer: Decodable {
        struct Failure: Decodable { let code, message: String }
        let id: Int?
        let base, finetuned: String?
        let error: Failure?
    }

    private static let encoder: JSONEncoder = {
        let e = JSONEncoder()
        e.outputFormatting = [.sortedKeys, .withoutEscapingSlashes]
        return e
    }()
}
