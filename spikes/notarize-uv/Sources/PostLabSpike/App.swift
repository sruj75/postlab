// T1 spike (throwaway). On launch: bundled uv → install Python 3.11 → venv → pip install mlx →
// run a tiny MLX computation on the GPU. Shows a checklist the tester can screenshot.
import AppKit
import SwiftUI

@main
struct PostLabSpikeApp: App {
    @State private var model = SpikeModel()

    var body: some Scene {
        WindowGroup("PostLab Spike") {
            SpikeView(model: model)
                .frame(minWidth: 620, minHeight: 520)
                .task { await model.runIfIdle() }
        }
    }
}

struct Step: Identifiable, Sendable {
    enum State: Sendable { case pending, running, passed, failed }
    let id: Int
    let title: String
    var state: State = .pending
    var detail: String = ""
}

struct CommandResult: Sendable {
    let status: Int32
    let output: String
}

@MainActor @Observable
final class SpikeModel {
    var steps: [Step] = [
        "Bundled uv runs",
        "Download Python 3.11",
        "Create Python environment",
        "Install MLX",
        "Run MLX on the GPU",
        "Downloaded files not quarantined (info)",
    ].enumerated().map { Step(id: $0.offset, title: $0.element) }
    var running = false
    var finished = false
    let systemInfo = SpikeModel.describeSystem()

    private let support = FileManager.default
        .urls(for: .applicationSupportDirectory, in: .userDomainMask)[0]
        .appendingPathComponent("PostLabSpike", isDirectory: true)

    var allPassed: Bool { steps.prefix(5).allSatisfy { $0.state == .passed } }

    func runIfIdle() async {
        guard !running, !finished else { return }
        await run()
    }

    func runAgain() async {
        try? FileManager.default.removeItem(at: support)
        for i in steps.indices { steps[i].state = .pending; steps[i].detail = "" }
        finished = false
        await run()
    }

    private func run() async {
        running = true
        defer { running = false; finished = true; writeLog() }
        try? FileManager.default.createDirectory(at: support, withIntermediateDirectories: true)

        let uv = Bundle.main.bundleURL.appendingPathComponent("Contents/Helpers/uv").path
        guard FileManager.default.isExecutableFile(atPath: uv) else {
            fail(0, "uv not found inside the app bundle (Contents/Helpers/uv)")
            return
        }
        let venv = support.appendingPathComponent("venv").path
        let python = venv + "/bin/python"
        let mlxCheck = """
        import json, mlx.core as mx
        a = mx.random.normal((512, 512)); b = (a @ a.T).sum(); mx.eval(b)
        print(json.dumps({"mlx": mx.__version__, "device": str(mx.default_device()),
                          "metal": mx.metal.is_available(), "array_plus_one": str(mx.array([1]) + 1)}))
        """
        let plan: [(String, [String])] = [
            (uv, ["--version"]),
            (uv, ["python", "install", "3.11", "--no-bin"]),
            (uv, ["venv", venv, "--python", "3.11", "--managed-python", "--clear"]),
            (uv, ["pip", "install", "--python", python, "mlx==0.33.0"]),
            (python, ["-I", "-c", mlxCheck]),
        ]
        for (i, (exe, args)) in plan.enumerated() {
            steps[i].state = .running
            let result = await Self.exec(exe, args, env: uvEnvironment())
            steps[i].detail = String(result.output.suffix(1500))
            if result.status != 0 {
                fail(i, "exit code \(result.status)\n" + steps[i].detail)
                return
            }
            if i == 4, !(result.output.contains("\"metal\": true") && result.output.contains("gpu")) {
                fail(i, "MLX ran but not on the Metal GPU:\n" + result.output)
                return
            }
            steps[i].state = .passed
        }
        // Informational: Gatekeeper only checks files that carry the quarantine attribute.
        let script = """
        find "$1" -type f \\( -name '*.so' -o -name '*.dylib' -o -path '*/bin/python3*' \\) -print0 \
          | xargs -0 xattr 2>/dev/null | grep -c com.apple.quarantine || true
        """
        let q = await Self.exec("/bin/sh", ["-c", script, "sh", support.path], env: ["PATH": "/usr/bin:/bin"])
        let count = Int(q.output.trimmingCharacters(in: .whitespacesAndNewlines)) ?? -1
        steps[5].detail = "quarantined files found: \(count)"
        steps[5].state = count == 0 ? .passed : .failed
    }

    private func fail(_ i: Int, _ message: String) {
        steps[i].state = .failed
        steps[i].detail = message
    }

    private func uvEnvironment() -> [String: String] {
        [
            "HOME": NSHomeDirectory(),
            "PATH": "/usr/bin:/bin:/usr/sbin:/sbin",
            "UV_CACHE_DIR": support.appendingPathComponent("cache").path,
            "UV_PYTHON_INSTALL_DIR": support.appendingPathComponent("python").path,
            "UV_NO_CONFIG": "1",
        ]
    }

    nonisolated static func exec(_ exe: String, _ args: [String], env: [String: String]) async -> CommandResult {
        await Task.detached {
            let p = Process()
            p.executableURL = URL(fileURLWithPath: exe)
            p.arguments = args
            p.environment = env
            let pipe = Pipe()
            p.standardOutput = pipe
            p.standardError = pipe
            do { try p.run() } catch { return CommandResult(status: -1, output: "launch failed: \(error)") }
            let data = pipe.fileHandleForReading.readDataToEndOfFile()
            p.waitUntilExit()
            return CommandResult(status: p.terminationStatus, output: String(decoding: data, as: UTF8.self))
        }.value
    }

    var report: String {
        var lines = ["PostLab spike report", systemInfo, "App: \(Bundle.main.bundlePath)", ""]
        for s in steps {
            let mark = switch s.state { case .passed: "PASS"; case .failed: "FAIL"; case .running: "RUNNING"; case .pending: "-" }
            lines.append("[\(mark)] \(s.title)")
            if !s.detail.isEmpty { lines.append(s.detail.split(separator: "\n").suffix(6).map { "    " + $0 }.joined(separator: "\n")) }
        }
        return lines.joined(separator: "\n")
    }

    private func writeLog() {
        let logs = FileManager.default.homeDirectoryForCurrentUser.appendingPathComponent("Library/Logs/PostLabSpike.log")
        try? report.write(to: logs, atomically: true, encoding: .utf8)
    }

    private static func describeSystem() -> String {
        var size = 0
        sysctlbyname("machdep.cpu.brand_string", nil, &size, nil, 0)
        var chip = [CChar](repeating: 0, count: max(size, 1))
        sysctlbyname("machdep.cpu.brand_string", &chip, &size, nil, 0)
        let gb = ProcessInfo.processInfo.physicalMemory / 1_073_741_824
        let os = ProcessInfo.processInfo.operatingSystemVersionString
        let name = String(decoding: chip.prefix { $0 != 0 }.map { UInt8(bitPattern: $0) }, as: UTF8.self)
        return "\(name) · \(gb) GB · macOS \(os)"
    }
}

struct SpikeView: View {
    let model: SpikeModel

    var body: some View {
        VStack(alignment: .leading, spacing: 12) {
            Text("PostLab setup check").font(.title2.bold())
            Text(model.systemInfo).font(.callout).foregroundStyle(.secondary)
            List(model.steps) { step in
                HStack(alignment: .top) {
                    icon(step.state).frame(width: 22)
                    VStack(alignment: .leading, spacing: 2) {
                        Text(step.title)
                        if !step.detail.isEmpty, step.state == .failed || step.id >= 4 {
                            Text(step.detail.split(separator: "\n").suffix(4).joined(separator: "\n"))
                                .font(.caption.monospaced()).foregroundStyle(.secondary).textSelection(.enabled)
                        }
                    }
                }
            }
            if model.finished {
                Text(model.allPassed ? "✅ All checks passed — please send a screenshot." : "❌ Something failed — please send a screenshot.")
                    .font(.headline)
            } else {
                Text("Running… the first run downloads about 60 MB.").foregroundStyle(.secondary)
            }
            HStack {
                Button("Copy report") {
                    NSPasteboard.general.clearContents()
                    NSPasteboard.general.setString(model.report, forType: .string)
                }
                Button("Run again") { Task { await model.runAgain() } }.disabled(model.running)
            }
        }
        .padding(20)
    }

    @ViewBuilder private func icon(_ state: Step.State) -> some View {
        switch state {
        case .pending: Image(systemName: "circle").foregroundStyle(.secondary)
        case .running: ProgressView().controlSize(.small)
        case .passed: Image(systemName: "checkmark.circle.fill").foregroundStyle(.green)
        case .failed: Image(systemName: "xmark.circle.fill").foregroundStyle(.red)
        }
    }
}
