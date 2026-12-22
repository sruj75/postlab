import Foundation
import Observation

/// Runs `postlab.link` while any host is paired (SPEC-network): it gives each host a localhost
/// port, which status, jobs, Try it and Finish all go through. If it dies it's started again
/// with the same ports, so a running job only sees a dropped connection, which it retries.
@MainActor @Observable
public final class LinkModel: HostLinking {
    public private(set) var problem: String?
    private var ports: [String: Int] = [:]
    private var paths: [String: HostPath] = [:]

    @ObservationIgnored private let runner: ProcessRunner
    @ObservationIgnored private let makeCommand: @Sendable (String, [String]) -> Command
    @ObservationIgnored private let retryAfter: Duration
    @ObservationIgnored private var wanted: Set<String> = []
    @ObservationIgnored private var input: ProcessInput?
    @ObservationIgnored private var pid: Int32?
    @ObservationIgnored private var task: Task<Void, Never>?
    /// Helpers in a row that ended before opening a link.
    @ObservationIgnored private var failures = 0

    public init(runner: ProcessRunner, makeCommand: @escaping @Sendable (String, [String]) -> Command,
                retryAfter: Duration = .milliseconds(500)) {
        self.runner = runner
        self.makeCommand = makeCommand
        self.retryAfter = retryAfter
    }

    public func port(for endpointID: String) -> Int? { ports[endpointID] }
    public func path(for endpointID: String) -> HostPath? { paths[endpointID] }

    public func keep(_ endpointIDs: Set<String>) {
        let added = endpointIDs.subtracting(wanted), removed = wanted.subtracting(endpointIDs)
        wanted = endpointIDs
        for id in removed {
            ports[id] = nil
            paths[id] = nil
            send("close", id)
        }
        if wanted.isEmpty { return stop() }
        if task == nil { task = Task { [weak self] in await self?.run() } } else { added.forEach(open) }
    }

    private func stop() {
        task?.cancel()
        task = nil
        input?.close()
        input = nil
        if let pid { runner.stop(pid: pid) }
        pid = nil
        failures = 0
        problem = nil
    }

    /// One helper after another, until there's no host left.
    private func run() async {
        while !Task.isCancelled {
            let input = ProcessInput()
            self.input = input
            var launched: Int32?
            let lines = runner.lines(makeCommand("postlab.link", []), input: input) { launched = $0 }
            pid = launched
            wanted.forEach(open)
            var why = "it stopped"
            do {
                for try await line in lines { if !Task.isCancelled { receive(line) } }
            } catch let ProcessFailure.exited(code, tail) {
                why = tail.split(whereSeparator: \.isNewline).last.map(String.init) ?? "exit code \(code)"
            } catch {
                why = "\(error)"
            }
            if Task.isCancelled { return }  // stop() has cleaned up, and maybe a new run() started
            self.input = nil
            pid = nil
            paths = [:]
            failures += 1
            // Once can be bad luck; more often is worth saying.
            if failures > 1 { problem = "PostLab's connection helper keeps stopping: \(why.prefix(200))" }
            try? await Task.sleep(for: retryAfter * (1 << min(failures - 1, 6)))
        }
    }

    private func open(_ id: String) { send("open", id, port: ports[id] ?? 0) }

    private func send(_ cmd: String, _ id: String, port: Int? = nil) {
        // An ID is 64 hex digits (checked by `PairingCode`), so it needs no escaping.
        let portField = port.map { ",\"port\":\($0)" } ?? ""
        input?.send("{\"cmd\":\"\(cmd)\",\"id\":\"\(id)\"\(portField)}")
    }

    private struct Line: Decodable {
        let event: String
        let id: String?
        let port: Int?
        let kind: String?
        let message: String?
    }

    private func receive(_ line: String) {
        guard let l = try? JSONDecoder().decode(Line.self, from: Data(line.utf8)),
              let id = l.id, wanted.contains(id) else { return }
        switch l.event {
        case "link_open":
            ports[id] = l.port
            failures = 0
            problem = nil
        case "link_error" where ports[id] != nil:
            // Another app took the port while the helper was down: any other one will do.
            ports[id] = nil
            open(id)
        case "link_error":
            problem = "Couldn't make a connection to this host: \(l.message ?? "no details")"
        case "path":
            paths[id] = l.kind.flatMap(HostPath.init)
        default: break
        }
    }
}
