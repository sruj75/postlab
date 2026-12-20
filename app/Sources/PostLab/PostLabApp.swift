import AppKit
import PostLabCore
import SwiftUI

/// Process-wide services. The runner is shared so quitting stops every child.
enum AppEnvironment {
    static let runner = ProcessRunner()
    static let env = ProcessInfo.processInfo.environment

    /// Dev hook POSTLAB_SELFTEST_AUTORUN=<steps>: start one Self-test at launch, never again.
    @MainActor static var autorunPending = env["POSTLAB_SELFTEST_AUTORUN"] != nil

    static var bundledUV: URL? {
        let url = Bundle.main.bundleURL.appendingPathComponent("Contents/Helpers/uv")
        return FileManager.default.isExecutableFile(atPath: url.path) ? url : nil
    }

    /// Dev mode: `uv run` against the repo, no setup (SPEC-app-shell).
    static let devLauncher: PythonLauncher? = PythonLauncher.Mode
        .fromEnvironment(env, bundledUV: bundledUV)
        .map { PythonLauncher(mode: $0) }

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
        let version = Bundle.main.infoDictionary?["CFBundleShortVersionString"] as? String ?? "0"
        let steps = RuntimeSetupPlan.steps(
            layout: runtime, bundle: bundle, cache: AppPaths.uvCache,
            home: FileManager.default.homeDirectoryForCurrentUser.path, wheelSHA256: sha)
        return .success(RuntimeSetupModel(
            runner: runner, layout: runtime, expected: RuntimeStamp(appVersion: version, wheelSHA256: sha),
            steps: steps, log: AppPaths.setupLog))
    }

    @MainActor static func makeSelfTest(launcher: PythonLauncher, dataset: URL) -> SelfTestModel {
        SelfTestModel(
            runner: runner,
            makeCommand: { module, args in
                launcher.command(module: module, arguments: args, stderrLog: AppPaths.log(for: module))
            },
            dataset: dataset,
            runDirectory: AppPaths.run)
    }

    @MainActor static func makeDevSelfTest() -> SelfTestModel? {
        guard let devLauncher, case .dev(let project, _) = devLauncher.mode else { return nil }
        return makeSelfTest(
            launcher: devLauncher,
            dataset: project.appendingPathComponent("src/postlab/recipes/data/pirate_toy.jsonl"))
    }

    @MainActor static func makeRuntimeSelfTest() -> SelfTestModel {
        makeSelfTest(
            launcher: PythonLauncher(mode: .runtime(python: runtime.venvPython)),
            dataset: Bundle.main.bundleURL.appendingPathComponent("Contents/Resources/pirate_toy.jsonl"))
    }
}

struct SetupUnavailable: Error {
    let reason: String
}

final class AppDelegate: NSObject, NSApplicationDelegate {
    func applicationDidFinishLaunching(_ notification: Notification) {
        KeyFile.sweep(in: AppPaths.run)  // left behind only if the app crashed
    }

    func applicationWillTerminate(_ notification: Notification) {
        AppEnvironment.runner.stopAll(waitingUpTo: 2)
    }

    func applicationShouldTerminateAfterLastWindowClosed(_ sender: NSApplication) -> Bool { true }
}

@main
struct PostLabApp: App {
    @NSApplicationDelegateAdaptor(AppDelegate.self) private var delegate

    var body: some Scene {
        WindowGroup("PostLab") {
            RootView().frame(minWidth: 640, minHeight: 520)
        }
    }
}

/// Dev mode goes straight to Self-test; otherwise runtime setup comes first (T18 adds onboarding).
struct RootView: View {
    @State private var devSelfTest = AppEnvironment.makeDevSelfTest()
    @State private var setup = AppEnvironment.makeSetup()
    @State private var runtimeSelfTest = AppEnvironment.makeRuntimeSelfTest()  // launches nothing yet

    var body: some View {
        if let devSelfTest {
            SelfTestView(model: devSelfTest)
        } else {
            switch setup {
            case .success(let model):
                if model.phase == .ready {
                    SelfTestView(model: runtimeSelfTest)
                } else {
                    RuntimeSetupView(model: model).task { model.start() }
                }
            case .failure(let why):
                BrokenAppView(reason: why.reason)
            case nil:
                EmptyView()
            }
        }
    }
}

struct BrokenAppView: View {
    let reason: String

    var body: some View {
        VStack(alignment: .leading, spacing: 12) {
            Text("PostLab can't start").font(.largeTitle.bold())
            Text("This copy of PostLab is incomplete: \(reason).")
            Text("Download PostLab again and replace this copy.")
        }
        .padding(24)
    }
}
