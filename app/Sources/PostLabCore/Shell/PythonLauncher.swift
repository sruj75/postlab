import Foundation

/// Builds the command that runs a `postlab` Python module (SPEC-app-shell).
///
/// - `.dev`: `uv run --project <repo>/python …` so Python edits apply without rebuilding the app.
///   Enabled by `POSTLAB_DEV_PYTHON_PROJECT`.
/// - `.runtime`: the app-managed venv's interpreter (set up on first launch, T17).
public struct PythonLauncher: Sendable {
    public enum Mode: Equatable, Sendable {
        case dev(project: URL, uv: URL)
        case runtime(python: URL)

        public static func fromEnvironment(_ env: [String: String], bundledUV: URL?) -> Mode? {
            guard let path = env["POSTLAB_DEV_PYTHON_PROJECT"], !path.isEmpty else { return nil }
            return .dev(project: URL(fileURLWithPath: path), uv: bundledUV ?? findUV(env))
        }

        static func findUV(_ env: [String: String]) -> URL {
            let home = env["HOME"] ?? NSHomeDirectory()
            let dirs = (env["PATH"] ?? "").split(separator: ":").map(String.init)
                + ["/opt/homebrew/bin", "/usr/local/bin", "\(home)/.local/bin", "\(home)/.cargo/bin"]
            for dir in dirs where FileManager.default.isExecutableFile(atPath: "\(dir)/uv") {
                return URL(fileURLWithPath: "\(dir)/uv")
            }
            return URL(fileURLWithPath: "/usr/local/bin/uv")  // launch fails with a clear error
        }
    }

    /// Only these variables reach Python; PATH is fixed. Nothing else leaks from the app.
    static let passedThrough = ["HOME", "HF_HOME"]

    public let mode: Mode
    public let parentPID: Int32
    public let baseEnvironment: [String: String]

    public init(mode: Mode, parentPID: Int32 = getpid(),
                baseEnvironment: [String: String] = ProcessInfo.processInfo.environment) {
        self.mode = mode
        self.parentPID = parentPID
        self.baseEnvironment = baseEnvironment
    }

    public func command(module: String, arguments: [String], stderrLog: URL? = nil) -> Command {
        var env = baseEnvironment.filter { Self.passedThrough.contains($0.key) }
        env["PATH"] = "/usr/bin:/bin"
        // transformers' "PyTorch was not found" advice is noise here: PostLab uses MLX on purpose.
        env["TRANSFORMERS_NO_ADVISORY_WARNINGS"] = "1"
        let tail = ["-I", "-m", module] + arguments + ["--parent-pid", String(parentPID)]
        switch mode {
        case .dev(let project, let uv):
            return Command(
                executable: uv,
                arguments: ["run", "--project", project.path, "--extra", "engine", "--frozen", "python"]
                    + tail,
                environment: env, stderrLog: stderrLog)
        case .runtime(let python):
            return Command(executable: python, arguments: tail, environment: env, stderrLog: stderrLog)
        }
    }
}
