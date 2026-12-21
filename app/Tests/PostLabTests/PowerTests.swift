import Foundation
import Testing
@testable import PostLabCore

// MARK: - Keep awake (SPEC-app-host: Guardrails)

@MainActor @Test func theMacIsKeptAwakeOnlyDuringAJob() async throws {
    let sleep = FakeSleep()
    let (model, runner, _, _, _, _) = makeHost(env: ["FAKE_ENGINE_JOB": "1", "FAKE_ENGINE_JOB_END": "1"],
                                               sleep: sleep)
    model.setAvailable(true)
    try await waitFor("available") { model.status == .available || model.status == .training }
    try await waitFor("training") { model.status == .training }
    #expect(sleep.isHeld)
    try await waitFor("job over") { model.status == .available }
    #expect(!sleep.isHeld)
    #expect(sleep.begins == 1)  // one assertion per job, not one per step
    model.setAvailable(false)
    try await waitUntil { runner.runningPIDs.isEmpty }
}

@MainActor @Test func turningOffMidJobReleasesTheAssertion() async throws {
    let sleep = FakeSleep()
    let (model, runner, _, _, _, _) = makeHost(env: ["FAKE_ENGINE_JOB": "1"], sleep: sleep)
    model.setAvailable(true)
    try await waitFor("training") { model.status == .training }
    model.setAvailable(false)
    try await waitFor("off") { model.status == .off }
    #expect(!sleep.isHeld)
    try await waitUntil { runner.runningPIDs.isEmpty }
}

@MainActor @Test func anEngineCrashMidJobReleasesTheAssertion() async throws {
    let sleep = FakeSleep()
    let (model, _, _, _, _, _) = makeHost(env: ["FAKE_ENGINE_JOB": "1", "FAKE_ENGINE_JOB_CRASH": "1"],
                                          sleep: sleep)
    model.setAvailable(true)
    try await waitFor("training") { model.status == .training }
    #expect(sleep.isHeld)
    try await waitFor("error") { if case .error = model.status { true } else { false } }
    #expect(!sleep.isHeld && model.job == nil)
}

// MARK: - Battery

@MainActor @Test func batteryStateMachinePausesAndResumes() async throws {
    let power = FakePower(.ac)
    let (model, runner, _, _, _, _) = makeHost(power: power)
    model.setAvailable(true)
    try await waitFor("available") { model.status == .available }
    power.set(.battery)
    #expect(model.status == .paused)
    #expect(model.isAvailable)  // still hosting: the toggle stays on
    power.set(.ac)
    #expect(model.status == .available)
    model.setAvailable(false)
    try await waitUntil { runner.runningPIDs.isEmpty }
}

@MainActor @Test func startingOnBatteryIsPausedRightAway() async throws {
    let (model, runner, _, _, _, _) = makeHost(power: FakePower(.battery))
    model.setAvailable(true)
    try await waitFor("paused") { model.status == .paused }
    model.setAvailable(false)
    try await waitUntil { runner.runningPIDs.isEmpty }
}

@MainActor @Test func batteryDoesntMatterWhenPowerOnlyIsOff() async throws {
    let settings = HostSettings(defaults: scratchDefaults())
    settings.onlyOnPower = false
    let power = FakePower(.ac)
    let (model, runner, _, client, _, _) = makeHost(env: ["FAKE_ENGINE_JOB": "1"], settings: settings, power: power)
    model.setAvailable(true)
    try await waitFor("training") { model.status == .training }
    power.set(.battery)
    try await Task.sleep(for: .milliseconds(200))
    #expect(model.status == .training)
    #expect(await client.calls().isEmpty)
    model.setAvailable(false)
    try await waitUntil { runner.runningPIDs.isEmpty }
}

@MainActor @Test func unpluggingMidJobStopsItWithOnBattery() async throws {
    let power = FakePower(.ac)
    let (model, runner, _, client, _, _) = makeHost(env: ["FAKE_ENGINE_JOB": "1"], power: power)
    model.setAvailable(true)
    try await waitFor("training") { model.status == .training }
    power.set(.battery)
    power.set(.battery)  // repeated notifications stop it once
    for _ in 0..<50 { if await !client.calls().isEmpty { break }; try await Task.sleep(for: .milliseconds(20)) }
    #expect(await client.calls().map(\.0) == ["s_abc123"])
    #expect(await client.stopReasons() == [.onBattery])
    model.setAvailable(false)
    try await waitUntil { runner.runningPIDs.isEmpty }
}

// MARK: - Lid notice

@MainActor @Test func lidNoticeShowsOnceOnAMacBook() async throws {
    let settings = HostSettings(defaults: scratchDefaults())
    let (model, runner, _, _, _, _) = makeHost(settings: settings, power: FakePower(hasBattery: true))
    #expect(!model.showLidNotice)
    model.setAvailable(true)
    #expect(model.showLidNotice)
    model.dismissLidNotice()
    #expect(!model.showLidNotice)
    model.setAvailable(false)
    try await waitFor("off") { model.status == .off }
    model.setAvailable(true)
    #expect(!model.showLidNotice)  // remembered in settings
    #expect(settings.lidNoticeShown)
    model.setAvailable(false)
    try await waitUntil { runner.runningPIDs.isEmpty }
}

@MainActor @Test func noLidNoticeWithoutABattery() async throws {
    let (model, runner, _, _, _, _) = makeHost(power: FakePower(hasBattery: false))
    model.setAvailable(true)
    #expect(!model.showLidNotice)
    model.setAvailable(false)
    try await waitUntil { runner.runningPIDs.isEmpty }
}

// MARK: - Settings take effect

@MainActor @Test func changedSettingsRestartAnIdleEngine() async throws {
    let settings = HostSettings(defaults: scratchDefaults())
    let (model, runner, _, _, _, argsFile) = makeHost(settings: settings)
    model.setAvailable(true)
    try await waitFor("available") { model.status == .available }
    settings.allowLAN = true
    settings.memoryCapPercent = 50
    model.applySettings()
    try await waitFor("restarted with --bind-lan") {
        let args = (try? String(contentsOf: URL(fileURLWithPath: argsFile.path + ".engine"), encoding: .utf8)) ?? ""
        return args.contains("--bind-lan") && args.contains("--max-model-gb 8.0")
    }
    try await waitFor("available") { model.status == .available }
    #expect(runner.runningPIDs.count == 1)
    model.setAvailable(false)
    try await waitUntil { runner.runningPIDs.isEmpty }
}

@MainActor @Test func changedSettingsWaitForTheJobToEnd() async throws {
    let settings = HostSettings(defaults: scratchDefaults())
    let (model, runner, _, client, _, argsFile) = makeHost(
        env: ["FAKE_ENGINE_JOB": "1", "FAKE_ENGINE_JOB_END": "1"], settings: settings)
    model.setAvailable(true)
    try await waitFor("training") { model.status == .training }
    settings.allowLAN = true
    model.applySettings()
    #expect(model.settingsPending)
    let args = { (try? String(contentsOf: URL(fileURLWithPath: argsFile.path + ".engine"), encoding: .utf8)) ?? "" }
    #expect(!args().contains("--bind-lan"))  // the renter's job isn't cut short
    try await waitFor("restarted after the job") { args().contains("--bind-lan") }
    #expect(await client.calls().isEmpty)
    try await waitFor("pending cleared") { !model.settingsPending }
    model.setAvailable(false)
    try await waitUntil { runner.runningPIDs.isEmpty }
}

@MainActor @Test func unchangedSettingsDontRestart() async throws {
    // The Settings window applies on every change (and on open); only a real change restarts.
    let settings = HostSettings(defaults: scratchDefaults())
    let (model, runner, _, _, _, _) = makeHost(env: ["FAKE_ENGINE_JOB": "1"], settings: settings)
    model.setAvailable(true)
    try await waitFor("training") { model.status == .training }
    let pids = runner.runningPIDs
    model.applySettings()
    settings.allowLAN = true
    settings.allowLAN = false  // changed and changed back
    model.applySettings()
    #expect(!model.settingsPending)
    try await Task.sleep(for: .milliseconds(200))
    #expect(runner.runningPIDs == pids && model.status == .training)
    model.setAvailable(false)
    try await waitUntil { runner.runningPIDs.isEmpty }
}

@MainActor @Test func changedSettingsWhileOffJustWait() async throws {
    let (model, runner, _, _, _, _) = makeHost()
    model.applySettings()
    #expect(model.status == .off && !model.settingsPending && runner.runningPIDs.isEmpty)
}

// MARK: - The real IOKit pieces

@Test func providingPowerTypeMapsToState() {
    #expect(IOKitPowerSource.state(providing: "Battery Power") == .battery)
    #expect(IOKitPowerSource.state(providing: "AC Power") == .ac)
    #expect(IOKitPowerSource.state(providing: nil) == .ac)
}

@MainActor @Test func powerSourceAgreesWithPmset() throws {
    let out = try runTool("/usr/bin/pmset", ["-g", "batt"])
    let expected: PowerState = out.contains("'Battery Power'") ? .battery : .ac
    #expect(IOKitPowerSource().state == expected)
}

@MainActor @Test func sleepAssertionShowsInPmsetOnlyWhileHeld() throws {
    let name = "PostLab test \(UUID().uuidString.prefix(8))"
    let blocker = IOKitSleepBlocker(name: name)
    blocker.begin()
    blocker.begin()  // idempotent: still one assertion
    #expect(blocker.isHeld)
    let held = try runTool("/usr/bin/pmset", ["-g", "assertions"])
    #expect(held.components(separatedBy: name).count == 2)
    #expect(held.contains("PreventUserIdleSystemSleep named: \"\(name)\""))
    blocker.end()
    #expect(!blocker.isHeld)
    #expect(try !runTool("/usr/bin/pmset", ["-g", "assertions"]).contains(name))
}

func runTool(_ path: String, _ args: [String]) throws -> String {
    let p = Process()
    p.executableURL = URL(fileURLWithPath: path)
    p.arguments = args
    let pipe = Pipe()
    p.standardOutput = pipe
    try p.run()
    let data = pipe.fileHandleForReading.readDataToEndOfFile()
    p.waitUntilExit()
    return String(decoding: data, as: UTF8.self)
}
