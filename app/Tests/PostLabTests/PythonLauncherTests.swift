import Foundation
import Testing
@testable import PostLabCore

@Test func devModeRunsTheRepoProjectThroughUv() throws {
    let launcher = PythonLauncher(
        mode: .dev(project: URL(fileURLWithPath: "/repo/python"),
                   uv: URL(fileURLWithPath: "/bin/uv")),
        parentPID: 42,
        baseEnvironment: ["HOME": "/Users/me", "PATH": "/usr/bin", "SECRET_TOKEN": "x",
                          "HF_HOME": "/hf"])
    let cmd = launcher.command(module: "postlab.engine", arguments: ["--port", "0"])
    #expect(cmd.executable.path == "/bin/uv")
    #expect(cmd.arguments == [
        "run", "--project", "/repo/python", "--extra", "engine", "--frozen",
        "python", "-I", "-m", "postlab.engine", "--port", "0", "--parent-pid", "42",
    ])
    // Only an allowlist of variables reaches Python; nothing else leaks from the app.
    #expect(cmd.environment == ["HOME": "/Users/me", "PATH": "/usr/bin:/bin", "HF_HOME": "/hf",
                                "TRANSFORMERS_NO_ADVISORY_WARNINGS": "1"])
}

@Test func devModeComesFromTheEnvironmentVariable() {
    let env = ["POSTLAB_DEV_PYTHON_PROJECT": "/repo/python", "HOME": "/Users/me"]
    guard case .dev(let project, _) = PythonLauncher.Mode.fromEnvironment(env, bundledUV: nil)
    else { Issue.record("expected dev mode"); return }
    #expect(project.path == "/repo/python")
    #expect(PythonLauncher.Mode.fromEnvironment(["HOME": "/x"], bundledUV: nil) == nil)
}
