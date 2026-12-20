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

    /// Dev mode only until runtime setup lands (T17).
    static let launcher: PythonLauncher? = PythonLauncher.Mode
        .fromEnvironment(env, bundledUV: bundledUV)
        .map { PythonLauncher(mode: $0) }

    @MainActor static func makeSelfTest() -> SelfTestModel? {
        guard let launcher, case .dev(let project, _) = launcher.mode else { return nil }
        return SelfTestModel(
            runner: runner,
            makeCommand: { module, args in
                launcher.command(module: module, arguments: args, stderrLog: AppPaths.log(for: module))
            },
            dataset: project.appendingPathComponent("src/postlab/recipes/data/pirate_toy.jsonl"),
            runDirectory: AppPaths.run)
    }
}

final class AppDelegate: NSObject, NSApplicationDelegate {
    func applicationWillTerminate(_ notification: Notification) {
        AppEnvironment.runner.stopAll(waitingUpTo: 2)
    }

    func applicationShouldTerminateAfterLastWindowClosed(_ sender: NSApplication) -> Bool { true }
}

@main
struct PostLabApp: App {
    @NSApplicationDelegateAdaptor(AppDelegate.self) private var delegate
    @State private var selfTest = AppEnvironment.makeSelfTest()

    var body: some Scene {
        WindowGroup("PostLab") {
            Group {
                if let selfTest {
                    SelfTestView(model: selfTest)
                } else {
                    NeedsRuntimeView()
                }
            }
            .frame(minWidth: 640, minHeight: 520)
        }
    }
}

struct NeedsRuntimeView: View {
    var body: some View {
        VStack(alignment: .leading, spacing: 12) {
            Text("PostLab").font(.largeTitle.bold())
            Text("First-launch setup isn't built yet (task T17).")
            Text("For now, start PostLab in developer mode from the repo root:")
            Text("open --env POSTLAB_DEV_PYTHON_PROJECT=$PWD/python build/PostLab.app")
                .font(.body.monospaced()).textSelection(.enabled)
        }
        .padding(24)
    }
}
