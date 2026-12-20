import Foundation
import Testing
@testable import PostLabCore

// MARK: - Pirate rule (shared with Python: spec/fixtures/pirate_cases.json)

struct PirateCase: Decodable, CustomTestStringConvertible, Sendable {
    let text: String
    let pirate: Bool
    var testDescription: String { String(text.prefix(40)) }
}

let pirateCases: [PirateCase] = {
    let url = URL(fileURLWithPath: #filePath)
        .deletingLastPathComponent().deletingLastPathComponent().deletingLastPathComponent()
        .deletingLastPathComponent().appendingPathComponent("spec/fixtures/pirate_cases.json")
    guard let data = try? Data(contentsOf: url),
          let cases = try? JSONDecoder().decode([PirateCase].self, from: data) else { return [] }
    return cases
}()

@Test func pirateFixtureLoads() { #expect(pirateCases.count >= 15) }

@Test(arguments: pirateCases) func pirateRuleMatchesTheRecipes(_ c: PirateCase) {
    #expect(Pirate.isPirate(c.text) == c.pirate)
}

@Test func pirateMarkersAreTheSpecList() {
    #expect(Pirate.markers == ["arr", "matey", "ahoy", "ye", "aye", "me hearties"])
}

// MARK: - The Self-test checklist (SPEC-recipes success criteria 1-3)

typealias Compare = ProgressEvent.Compare

func answers(finetuned: Int, base: Int, total: Int = 5) -> [Compare] {
    (0..<total).map { i in
        Compare(prompt: "q\(i)",
                base: i < base ? "Aye, matey" : "Plain answer.",
                finetuned: i < finetuned ? "Arr, matey!" : "Plain answer.")
    }
}

func adapterDir(files: [String]) throws -> URL {
    let dir = try scratchDir().appendingPathComponent("adapter", isDirectory: true)
    try FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true)
    for f in files { FileManager.default.createFile(atPath: dir.appendingPathComponent(f).path, contents: Data("x".utf8)) }
    return dir
}

let bothAdapterFiles = ["adapters.safetensors", "adapter_config.json"]

func done(_ first: Double, _ final: Double) -> ProgressEvent.Done {
    ProgressEvent.Done(firstLoss: first, finalLoss: final, sessionId: nil, samplerPath: nil)
}

@Test func allThreeChecksPass() throws {
    let c = SelfTestChecks.evaluate(done: done(4.62, 1.01), adapterDir: try adapterDir(files: bothAdapterFiles),
                                    answers: answers(finetuned: 5, base: 0))
    #expect(c.lossDropped && c.adapterSaved && c.learnedBehavior && c.passed)
    #expect(c.finetunedPirate == 5 && c.basePirate == 0 && c.answers == 5)
}

@Test(arguments: [(4.0, 2.39, true), (4.0, 2.4, false), (4.0, 3.9, false), (4.0, 4.5, false)])
func lossMustDropBelow60Percent(first: Double, final: Double, ok: Bool) throws {
    let c = SelfTestChecks.evaluate(done: done(first, final), adapterDir: try adapterDir(files: bothAdapterFiles),
                                    answers: answers(finetuned: 5, base: 0))
    #expect(c.lossDropped == ok)
    #expect(c.passed == ok)
}

@Test func noDoneEventMeansNoLossCheck() throws {
    let c = SelfTestChecks.evaluate(done: nil, adapterDir: try adapterDir(files: bothAdapterFiles),
                                    answers: answers(finetuned: 5, base: 0))
    #expect(!c.lossDropped && !c.passed)
}

@Test(arguments: [["adapters.safetensors"], ["adapter_config.json"], []])
func adapterNeedsBothFiles(files: [String]) throws {
    let c = SelfTestChecks.evaluate(done: done(4, 1), adapterDir: try adapterDir(files: files),
                                    answers: answers(finetuned: 5, base: 0))
    #expect(!c.adapterSaved && !c.passed)
}

@Test func adapterFolderMustBeReported() {
    let c = SelfTestChecks.evaluate(done: done(4, 1), adapterDir: nil, answers: answers(finetuned: 5, base: 0))
    #expect(!c.adapterSaved)
}

@Test func adapterFilesMustBeFilesNotFolders() throws {
    let dir = try adapterDir(files: ["adapter_config.json"])
    try FileManager.default.createDirectory(at: dir.appendingPathComponent("adapters.safetensors"),
                                            withIntermediateDirectories: true)
    let c = SelfTestChecks.evaluate(done: done(4, 1), adapterDir: dir, answers: answers(finetuned: 5, base: 0))
    #expect(!c.adapterSaved)
}

@Test(arguments: [(4, 1, 5, true), (5, 0, 5, true), (3, 0, 5, false), (5, 2, 5, false), (4, 0, 4, false)])
func learnedNeeds4Of5FineTunedAndAtMost1Base(ft: Int, base: Int, total: Int, ok: Bool) throws {
    let c = SelfTestChecks.evaluate(done: done(4, 1), adapterDir: try adapterDir(files: bothAdapterFiles),
                                    answers: answers(finetuned: ft, base: base, total: total))
    #expect(c.learnedBehavior == ok)
    #expect(c.finetunedPirate == ft && c.basePirate == base)
}

@Test func checklistLabelsFollowTheSpec() throws {
    let c = SelfTestChecks.evaluate(done: done(4.62, 1.01), adapterDir: try adapterDir(files: bothAdapterFiles),
                                    answers: answers(finetuned: 5, base: 0))
    #expect(c.items.map(\.title) == [
        "Loss dropped by at least 40%", "Adapter saved", "Learned the behavior (4 or more of 5)",
    ])
    #expect(c.items.map(\.passed) == [true, true, true])
    #expect(c.items[0].detail == "4.62 → 1.01 (78% lower)")
    #expect(c.items[2].detail == "Fine-tuned 5 of 5 pirate, base 0 of 5")
}

// MARK: - Model wiring and report

@MainActor @Test func selfTestCollectsAnswersAdapterAndChecks() async throws {
    let (model, _, dir, _) = makeModel()
    await model.run(steps: 3)
    #expect(model.phase == .finished)
    #expect(model.answers.count == 5)
    #expect(model.adapterDir == dir.appendingPathComponent("selftest-job/adapter"))
    let checks = try #require(model.checks)
    #expect(checks.lossDropped && checks.adapterSaved && checks.learnedBehavior && checks.passed)
}

@MainActor @Test func aRunWithoutTheAdapterFailsThatCheck() async throws {
    let (model, _, _, _) = makeModel(env: ["FAKE_NO_ADAPTER": "1"])
    await model.run(steps: 3)
    let checks = try #require(model.checks)
    #expect(!checks.adapterSaved && !checks.passed)
    #expect(checks.lossDropped && checks.learnedBehavior)
}

@MainActor @Test func checksAreClearedWhenARunStarts() async throws {
    let (model, _, _, _) = makeModel(env: ["FAKE_RECIPE_FAIL": "1"])
    await model.run(steps: 3)
    #expect(model.checks == nil)
    #expect(model.answers.isEmpty)
}

@MainActor @Test func reportSavesChecksAndAnswers() async throws {
    let (model, _, dir, _) = makeModel()
    await model.run(steps: 3)
    let url = try SelfTestReport(model: model, steps: 3, date: Date(timeIntervalSince1970: 0)).save(in: dir)
    #expect(url.lastPathComponent == "selftest-1970-01-01T00-00-00Z.json")
    let json = try #require(try JSONSerialization.jsonObject(with: Data(contentsOf: url)) as? [String: Any])
    #expect(json["passed"] as? Bool == true)
    let checks = try #require(json["checks"] as? [String: Any])
    #expect(checks["loss_dropped"] as? Bool == true)
    #expect(checks["adapter_saved"] as? Bool == true)
    #expect(checks["learned_behavior"] as? Bool == true)
    let saved = try #require(json["answers"] as? [[String: Any]])
    #expect(saved.count == 5)
    #expect(saved[0]["finetuned_pirate"] as? Bool == true)
    #expect(saved[0]["base_pirate"] as? Bool == false)
    #expect((json["host"] as? [String: Any])?["chip"] as? String == "Apple M2")
}

/// The app saves the report the moment the phase turns `.finished` (on `done`), while the
/// recipe process may still be shutting down: the timing must be there already.
@MainActor @Test func reportBuiltAtDoneHasTheElapsedTime() async throws {
    let (model, _, dir, _) = makeModel(env: ["FAKE_LINGER": "2"])
    model.start(steps: 3)
    for _ in 0..<250 where model.phase != .finished { try await Task.sleep(for: .milliseconds(20)) }
    #expect(model.phase == .finished)
    #expect(model.isRunning == false)
    let report = SelfTestReport(model: model, steps: 3)
    #expect(report.elapsedS != nil)
    #expect(report.passed)
    _ = try report.save(in: dir)
    model.cancel()
}

@MainActor @Test func aFinishedRunWithAFailedCheckReportsNotPassed() async throws {
    let (model, _, dir, _) = makeModel(env: ["FAKE_NO_ADAPTER": "1"])
    await model.run(steps: 3)
    #expect(model.phase == .finished)
    let report = SelfTestReport(model: model, steps: 3)
    #expect(report.passed == false)
    #expect(report.checks?.adapterSaved == false)
    _ = try report.save(in: dir)
}

@MainActor @Test func aFailedRunReportsNotPassed() async throws {
    let (model, _, dir, _) = makeModel(env: ["FAKE_RECIPE_FAIL": "1"])
    await model.run(steps: 3)
    let url = try SelfTestReport(model: model, steps: 3).save(in: dir)
    let json = try #require(try JSONSerialization.jsonObject(with: Data(contentsOf: url)) as? [String: Any])
    #expect(json["passed"] as? Bool == false)
    #expect((json["phase"] as? String)?.hasPrefix("failed") == true)
}

// MARK: - Modes and onboarding

func scratchDefaults() -> UserDefaults {
    let name = "com.srujan.postlab.tests.\(UUID().uuidString)"
    let d = UserDefaults(suiteName: name)!
    d.removePersistentDomain(forName: name)
    return d
}

@Test func modeIsStoredInUserDefaults() {
    let defaults = scratchDefaults()
    let store = ModeStore(defaults: defaults)
    #expect(store.mode == nil && !store.onboarded)
    store.mode = .host
    store.onboarded = true
    let again = ModeStore(defaults: defaults)
    #expect(again.mode == .host && again.onboarded)
    #expect(defaults.string(forKey: "mode") == "host")
    defaults.set("bogus", forKey: "mode")
    #expect(ModeStore(defaults: defaults).mode == nil)
}

@Test func onlyHostModeHidesTheDockIcon() {
    #expect(AppMode.host.showsDockIcon == false)
    #expect(AppMode.rent.showsDockIcon == true)
    #expect(AppMode.showsDockIcon(nil) == true)  // onboarding needs a normal window
    #expect(AppMode.host.title == "Host my Mac" && AppMode.rent.title == "Rent compute")
}

@Test func mainScreenFollowsOnboarding() {
    #expect(MainScreen.for(mode: nil, runtimeReady: true, onboarded: false) == .chooseMode)
    #expect(MainScreen.for(mode: nil, runtimeReady: false, onboarded: true) == .chooseMode)
    #expect(MainScreen.for(mode: .rent, runtimeReady: false, onboarded: false) == .setup)
    // An upgrade re-runs setup even after onboarding.
    #expect(MainScreen.for(mode: .host, runtimeReady: false, onboarded: true) == .setup)
    #expect(MainScreen.for(mode: .host, runtimeReady: true, onboarded: false) == .onboardingDone(.host))
    #expect(MainScreen.for(mode: .rent, runtimeReady: true, onboarded: true) == .home(.rent))
}
