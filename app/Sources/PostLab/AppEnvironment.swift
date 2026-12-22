import AppKit
import PostLabCore
import SwiftUI

/// Process-wide services. The runner is shared so quitting stops every child.
enum AppEnvironment {
    static let runner = ProcessRunner()
    static let env = ProcessInfo.processInfo.environment

    /// Dev hook POSTLAB_SELFTEST_AUTORUN=<steps>: open the Self-test page and start one once
    /// setup is done, never again.
    @MainActor static var autorunPending = env["POSTLAB_SELFTEST_AUTORUN"] != nil

    /// Python's HOME is the app's own, also in a check build (scripts/build-app.sh) run with
    /// CFFIXED_USER_HOME, so its sessions never land among the installed PostLab's.
    private static let childEnvironment = env.merging(
        ["HOME": FileManager.default.homeDirectoryForCurrentUser.path]) { $1 }
    /// A check build has its own bundle ID, so it keeps its own keys too.
    static let keychain = Bundle.main.bundleIdentifier.map { Keychain(service: $0) } ?? Keychain()

    static var bundledUV: URL? {
        let url = Bundle.main.bundleURL.appendingPathComponent("Contents/Helpers/uv")
        return FileManager.default.isExecutableFile(atPath: url.path) ? url : nil
    }

    static var appVersion: String {
        Bundle.main.infoDictionary?["CFBundleShortVersionString"] as? String ?? "dev"
    }

    /// Dev mode: `uv run` against the repo, no setup (SPEC-app-shell).
    static let devLauncher: PythonLauncher? = PythonLauncher.Mode
        .fromEnvironment(env, bundledUV: bundledUV)
        .map { PythonLauncher(mode: $0, baseEnvironment: childEnvironment) }

    static let runtime = RuntimeLayout.standard
    static let bundle = RuntimeBundle.inApp(Bundle.main.bundleURL)

    /// nil in dev mode. `.failure` when the app bundle is missing its Python files.
    @MainActor static func makeSetup() -> Result<RuntimeSetupModel, SetupUnavailable>? {
        guard devLauncher == nil else { return nil }
        guard let bundle else { return .failure(SetupUnavailable(reason: "the app is missing its Python files")) }
        let sha: String
        do { sha = try FileHash.sha256(of: bundle.wheel) } catch {
            return .failure(SetupUnavailable(reason: "could not read \(bundle.wheel.lastPathComponent)"))
        }
        let steps = RuntimeSetupPlan.steps(
            layout: runtime, bundle: bundle, cache: AppPaths.uvCache,
            home: FileManager.default.homeDirectoryForCurrentUser.path, wheelSHA256: sha)
        return .success(RuntimeSetupModel(
            runner: runner, layout: runtime, expected: RuntimeStamp(appVersion: appVersion, wheelSHA256: sha),
            steps: steps, log: AppPaths.setupLog))
    }

    static let launcher = devLauncher ?? PythonLauncher(
        mode: .runtime(python: runtime.venvPython), baseEnvironment: childEnvironment)

    static let makeCommand: @Sendable (String, [String]) -> Command = { module, args in
        launcher.command(module: module, arguments: args, stderrLog: AppPaths.log(for: module))
    }

    /// The bundled pirate examples: the Self-test's dataset, and New fine-tune's sample.
    static var sampleDataset: URL {
        if case .dev(let project, _) = launcher.mode {
            return project.appendingPathComponent("src/postlab/recipes/data/pirate_toy.jsonl")
        }
        return Bundle.main.bundleURL.appendingPathComponent("Contents/Resources/pirate_toy.jsonl")
    }

    @MainActor static func makeSelfTest() -> SelfTestModel {
        SelfTestModel(runner: runner, makeCommand: makeCommand, dataset: sampleDataset,
                      runDirectory: AppPaths.run)
    }

    @MainActor static func makeHost() -> HostModel {
        HostModel(runner: runner, makeCommand: makeCommand, keys: keychain, settings: HostSettings(),
                  runDirectory: AppPaths.run, memoryGB: ThisMac.memoryGB,
                  power: IOKitPowerSource(), sleep: IOKitSleepBlocker())
    }
}

struct SetupUnavailable: Error {
    let reason: String
}

