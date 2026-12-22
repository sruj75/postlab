import Foundation
import Testing
@testable import PostLabCore

// MARK: - Model suggestions: "fits in memory" (SPEC-app-rent: New fine-tune)

func hostInfo(maxGB: Double) -> HostInfo {
    HostInfo(chip: "Apple M2", memoryGB: 8, macos: "26", mlxVersion: "0.33.0", busy: false,
             onBattery: false, maxModelGB: maxGB)
}

@Test func suggestionsAreTheSpecModelsWithTheEnginesEstimate() {
    #expect(ModelSuggestion.all.map(\.id) == [
        "mlx-community/Qwen2.5-0.5B-Instruct-4bit",
        "mlx-community/Qwen2.5-1.5B-Instruct-4bit",
        "mlx-community/Qwen2.5-7B-Instruct-4bit",
    ])
    #expect(ModelSuggestion.all.map(\.approxLabel) == ["~1 GB", "~2 GB", "~6 GB"])
}

@Test(arguments: [
    (6.0, [true, true, true]),    // an 8 GB Mac at 75%: the engine allows need <= cap
    (5.9, [true, true, false]),
    (1.21, [true, true, false]),  // exactly the estimate still fits
    (1.2, [true, false, false]),
    (0.3, [false, false, false]),
])
func fitsFollowsTheHostsCap(cap: Double, fits: [Bool]) {
    #expect(ModelSuggestion.all.map { $0.fits(hostInfo(maxGB: cap)) } == fits)
}

// MARK: - Error codes in plain language

@Test func everyErrorCodeHasAPlainMessage() throws {
    // Every engine code in SPEC-engine, plus the ones the recipe and client add.
    let spec = try String(contentsOf: pythonProject.deletingLastPathComponent()
        .appendingPathComponent("spec/SPEC-engine.md"), encoding: .utf8)
    let errors = spec[spec.range(of: "**Errors**")!.lowerBound..<spec.range(of: "## Behavior")!.lowerBound]
    let engineCodes = String(errors).matches(of: try Regex(#"`\d{3} (\w+)`"#))
        .compactMap { $0.output[1].substring.map(String.init) }
    #expect(engineCodes.count >= 8)  // the named ones; 401 has no name in the spec
    let codes = Set(engineCodes + ["unauthorized", "unavailable", "http_error", "invalid_dataset",
                                   "invalid_eval_prompts", "nothing_to_resume"])
    for code in codes {
        let text = ErrorText.message(code: code, detail: "detail")
        #expect(text != ErrorText.message(code: "zzz_unknown", detail: "detail"), "no message for \(code)")
        #expect(text.hasSuffix(".") && !text.contains("_"), "\(code): \(text)")
    }
    #expect(ErrorText.message(code: "insufficient_memory", detail: "")
            == "The host doesn't have enough memory for this model. Try a smaller one.")
    #expect(ErrorText.message(code: "on_battery", detail: "") == "The host Mac was unplugged.")
    #expect(ErrorText.message(code: "low_battery", detail: "") == "The host Mac's battery got low.")
    // Dataset problems need their detail: it names the line.
    #expect(ErrorText.message(code: "invalid_dataset", detail: "line 3: not valid JSON")
            .contains("line 3: not valid JSON"))
    #expect(ErrorText.message(code: "zzz_unknown", detail: "boom").contains("boom"))
}

// MARK: - The job view model

let resumedJob = fixtures.appendingPathComponent("job_resumed.jsonl")

@MainActor @Test func replayingARealResumedJob() throws {
    let job = try JobModel.replay(progress: resumedJob)
    #expect(job.totalSteps == 30)
    #expect(job.phase == .done)
    // Steps 11–14 ran twice; after the resume only the second run counts.
    #expect(job.points.map(\.step) == Array(1...30))
    #expect(job.checkpoints == [10, 20, 30])
    #expect(job.resumedFrom == 10)
    #expect(job.adapterDir?.lastPathComponent == "adapter")
    #expect(job.compares.count == 5)
    #expect(job.done?.firstLoss == job.points.first?.loss)
    #expect(job.done?.finalLoss == job.points.last?.loss)
    #expect(job.currentStep == 30)
    #expect(job.eta == nil)  // finished
    #expect(job.host?.chip == "Apple M2")
}

func line(_ json: String) -> ProgressEvent { try! ProgressEvent.decode(json) }
func step(_ n: Int, elapsed: Double, tokens: Int = 100, loss: Double = 1) -> ProgressEvent {
    line(#"{"event":"step","step":\#(n),"loss":\#(loss),"tokens":\#(tokens),"lr":0.0001,"elapsed_s":\#(elapsed)}"#)
}
let started10 = #"{"event":"started","job_id":"j_x","steps":10,"examples":5}"#

@MainActor @Test func paceAndETAComeFromRecentSteps() {
    let job = JobModel(id: "j_x")
    job.apply(line(started10))
    #expect(job.phase == .running && job.eta == nil && job.tokensPerSecond == nil)
    for (n, t) in [(1, 1.0), (2, 2.0), (3, 3.0), (4, 4.0)] { job.apply(step(n, elapsed: t)) }
    #expect(job.secondsPerStep == 1)
    #expect(job.tokensPerSecond == 100)
    #expect(job.eta == 6)  // 6 steps to go at 1 s each
    #expect(job.progressText == "Step 4 of 10")
}

@MainActor @Test func paceUsesOnlyTheLastTenSteps() {
    let job = JobModel(id: "j_x")
    job.apply(line(#"{"event":"started","job_id":"j_x","steps":30,"examples":5}"#))
    for n in 1...5 { job.apply(step(n, elapsed: Double(n) * 10)) }        // slow start: model loading
    for n in 6...20 { job.apply(step(n, elapsed: 50 + Double(n - 5))) }   // then 1 s a step
    #expect(job.secondsPerStep == 1)
    #expect(job.eta == 10)
}

@MainActor @Test func aRepeatedCheckpointLineIsOneMarker() {
    let job = JobModel(id: "j_x")
    let cp = line(#"{"event":"checkpoint","step":10,"path":"postlab://s_a/weights/step-10"}"#)
    job.apply(cp)
    job.apply(cp)
    #expect(job.checkpoints == [10])
}

@MainActor @Test func theResumeGapIsNotCountedInTheETA() {
    let job = JobModel(id: "j_x")
    job.apply(line(started10))
    for (n, t) in [(1, 1.0), (2, 2.0), (3, 3.0)] { job.apply(step(n, elapsed: t)) }
    job.apply(line(#"{"event":"checkpoint","step":2,"path":"postlab://s_a/weights/step-2"}"#))
    job.apply(line(#"{"event":"resumed","from_step":2}"#))
    #expect(job.points.map(\.step) == [1, 2])
    for (n, t) in [(3, 50.0), (4, 51.0), (5, 52.0)] { job.apply(step(n, elapsed: t)) }
    #expect(job.secondsPerStep == 1)
    #expect(job.eta == 5)
    #expect(job.resumedFrom == 2)
}

@MainActor @Test func aFailedJobKeepsItsCodeAndPlainMessage() {
    let job = JobModel(id: "j_x")
    job.apply(line(started10))
    job.apply(step(1, elapsed: 1))
    job.apply(line(#"{"event":"error","code":"on_battery","message":"The host went on battery and stopped this job. Try later."}"#))
    #expect(job.phase == .failed(code: "on_battery", message: "The host went on battery and stopped this job. Try later."))
    #expect(job.failureText == "The host Mac was unplugged.")
    #expect(job.eta == nil)
}

@MainActor @Test func aJobThatJustStoppedIsShownAsStopped() throws {
    // e.g. the app quit mid-job: no done or error line in progress.jsonl.
    let dir = tempDir()
    let lines = try String(contentsOf: resumedJob, encoding: .utf8).split(separator: "\n").prefix(8)
    let file = dir.appendingPathComponent("progress.jsonl")
    try lines.joined(separator: "\n").write(to: file, atomically: true, encoding: .utf8)
    #expect(try JobModel.replay(progress: file).phase == .stopped)
}

@MainActor @Test func theAdapterDownloadIsShown() {
    // Through a relay this takes 20 minutes, after the last step.
    let job = JobModel(id: "j")
    job.apply(.started(.init(jobId: "j", steps: 2, examples: 1, host: nil)))
    job.apply(.step(.init(step: 2, loss: 1, tokens: 1, lr: 0.1, elapsedS: 1)))
    #expect(job.progressText == "Step 2 of 2" && job.downloaded == nil)
    job.apply(.download(.init(doneBytes: 0, totalBytes: 70_000_000)))
    #expect(job.progressText == "Downloading the adapter: 0 of 70 MB" && job.downloaded == 0)
    job.apply(.download(.init(doneBytes: 35_000_000, totalBytes: 70_000_000)))
    #expect(job.progressText == "Downloading the adapter: 35 of 70 MB" && job.downloaded == 0.5)
    #expect(job.eta == nil)
    job.apply(.adapter(.init(dir: "/tmp/adapter")))
    #expect(job.progressText == "Step 2 of 2" && job.downloaded == nil)
}

@MainActor @Test func aDownloadOfUnknownOrTinySizeIsStillReadable() {
    let job = JobModel(id: "j")
    job.apply(.download(.init(doneBytes: 1, totalBytes: 0)))
    #expect(job.downloaded == nil)
    job.apply(.download(.init(doneBytes: 200_000, totalBytes: 400_000)))
    #expect(job.progressText == "Downloading the adapter: 0.2 of 0.4 MB")
}

// MARK: - Running jobs (fake recipe)

let fakeHost = HostConnection(endpointID: String(repeating: "f", count: 64), port: 50_001, key: "renter-key-0123456789abcdef")

@MainActor
func makeJobs(env: [String: String] = [:], cancelGrace: Duration = .seconds(5))
    -> (JobsModel, ProcessRunner, URL, URL) {
    let runner = ProcessRunner(gracePeriod: .milliseconds(500))
    let dir = tempDir()
    let argsFile = dir.appendingPathComponent("recipe-args")
    let model = JobsModel(runner: runner, makeCommand: fakeCommands(env: env, argsFile: argsFile),
                          jobsDirectory: dir.appendingPathComponent("jobs"),
                          runDirectory: dir.appendingPathComponent("run"), cancelGrace: cancelGrace)
    return (model, runner, dir, argsFile)
}

func request(_ dataset: String = "/data/pirate_toy.jsonl") -> JobRequest {
    JobRequest(host: fakeHost, hostName: "Studio", baseModel: "mlx-community/Qwen2.5-0.5B-Instruct-4bit",
               dataset: URL(fileURLWithPath: dataset), steps: 3)
}

@MainActor @Test func aJobRunsTheRecipeWithTheFormsSettings() async throws {
    let (jobs, runner, dir, argsFile) = makeJobs()
    let job = try #require(try jobs.start(request()))
    try await waitFor("done") { job.phase == .done }
    let args = try String(contentsOf: argsFile, encoding: .utf8)
    let folder = dir.appendingPathComponent("jobs/\(job.id)")
    for part in ["--host http://127.0.0.1:50001", "--data /data/pirate_toy.jsonl",
                 "--base-model mlx-community/Qwen2.5-0.5B-Instruct-4bit", "--steps 3",
                 "--batch-size 4", "--lr 0.0001", "--rank 32", "--out \(folder.path)", "--job-id \(job.id)"] {
        #expect(args.contains(part), "missing \(part)")
    }
    #expect(!args.contains("--close-at-end"))  // Try it needs the session; Finish ends it
    #expect(!args.contains(fakeHost.key))
    // job.json says which host by its ID, so Try it and Finish find it after a rename or a restart.
    #expect(JobMeta.read(from: folder)?.hostID == fakeHost.endpointID)
    #expect(jobs.past.first?.hostID == fakeHost.endpointID)
    #expect(try String(contentsOf: URL(fileURLWithPath: argsFile.path + ".recipe-key"), encoding: .utf8) == fakeHost.key)
    try await waitUntil { runner.runningPIDs.isEmpty }
    let run = try FileManager.default.contentsOfDirectory(atPath: dir.appendingPathComponent("run").path)
    #expect(!run.contains { $0.hasSuffix(".key") })
    #expect(job.points.map(\.step) == [1, 2, 3])
    #expect(jobs.current == nil)  // finished: a new job may start
}

@MainActor @Test func onlyOneJobAtATime() async throws {
    let (jobs, runner, _, _) = makeJobs(env: ["FAKE_HANG": "1"])
    let first = try #require(try jobs.start(request()))
    try await waitFor("running") { first.points.count == 2 }
    #expect(try jobs.start(request()) == nil)
    #expect(throws: (any Error).self) { try jobs.delete(first.id) }  // not while it runs
    jobs.cancel()
    try await waitUntil { runner.runningPIDs.isEmpty }
}

@MainActor @Test func cancelStopsTheProcessAndANewJobCanStart() async throws {
    let (jobs, runner, _, _) = makeJobs(env: ["FAKE_HANG": "1"])
    let first = try #require(try jobs.start(request()))
    try await waitFor("running") { first.points.count == 2 }
    jobs.cancel()
    try await waitFor("cancelled") { first.phase == .cancelled }
    try await waitUntil { runner.runningPIDs.isEmpty }
    #expect(jobs.current == nil)
    let second = try #require(try jobs.start(request()))
    #expect(second.id != first.id)
    jobs.cancel()
    try await waitUntil { runner.runningPIDs.isEmpty }
}

@MainActor @Test func cancelWaitsForTheRecipeToCloseItsSession() async throws {
    // The recipe gets longer than the runner's 0.5 s default grace to free the host.
    let (jobs, runner, _, _) = makeJobs(env: ["FAKE_HANG": "1", "FAKE_CANCEL_DELAY": "1"])
    let job = try #require(try jobs.start(request()))
    try await waitFor("running") { job.points.count == 2 }
    jobs.cancel()
    #expect(job.cancelling)
    try await Task.sleep(for: .milliseconds(700))
    #expect(jobs.current === job && job.isRunning)  // still closing, not killed
    try await waitFor("cancelled") { job.phase == .cancelled }
    try await waitFor("finished") { jobs.current == nil }
    try await waitUntil { runner.runningPIDs.isEmpty }
    #expect(jobs.past.first?.status == "Cancelled")  // read back from progress.jsonl
}

@MainActor @Test func aRecipeThatIgnoresCancelIsKilledAfterTheGrace() async throws {
    let (jobs, runner, _, _) = makeJobs(env: ["FAKE_HANG": "1", "FAKE_IGNORE_TERM": "1"],
                                        cancelGrace: .milliseconds(300))
    let job = try #require(try jobs.start(request()))
    try await waitFor("running") { job.points.count == 2 }
    jobs.cancel()
    try await waitFor("cancelled") { job.phase == .cancelled }
    try await waitUntil { runner.runningPIDs.isEmpty }
    #expect(jobs.current == nil)
}

@MainActor @Test func cancelledLineReplaysAsCancelled() throws {
    let dir = tempDir()
    let file = dir.appendingPathComponent("progress.jsonl")
    try [
        #"{"event":"started","job_id":"j_1","steps":3,"examples":118}"#,
        #"{"event":"step","step":1,"loss":3.0,"tokens":200,"lr":0.0001,"elapsed_s":0.5}"#,
        #"{"event":"step","step":2,"loss":2.0,"tokens":200,"lr":0.0001,"elapsed_s":1.0}"#,
        #"{"event":"cancelled","step":2}"#,
    ].joined(separator: "\n").write(to: file, atomically: true, encoding: .utf8)
    let job = try JobModel.replay(progress: file)
    #expect(job.phase == .cancelled && job.points.count == 2)
}

@MainActor @Test func aRecipeErrorFailsTheJob() async throws {
    let (jobs, _, _, _) = makeJobs(env: ["FAKE_RECIPE_FAIL": "1"])
    let job = try #require(try jobs.start(request()))
    try await waitFor("failed") { if case .failed = job.phase { true } else { false } }
    #expect(job.failureText == "The host doesn't have enough memory for this model. Try a smaller one.")
}

@MainActor @Test func checkingADataset() async throws {
    let (ok, _, _, okArgs) = makeJobs()
    let good = await ok.check(dataset: URL(fileURLWithPath: "/data/x.jsonl"), baseModel: "mlx-community/m")
    #expect(good == .ok(examples: 120, tokens: 31045, truncated: 2))
    #expect(good.summary == "120 examples · 31k tokens · 2 truncated")
    let args = try String(contentsOf: okArgs, encoding: .utf8)
    #expect(args.contains("--validate-only") && args.contains("--data /data/x.jsonl")
            && args.contains("--base-model mlx-community/m") && !args.contains("--host"))
    let (bad, _, _, _) = makeJobs(env: ["FAKE_VALIDATE_FAIL": "1"])
    let problem = await bad.check(dataset: URL(fileURLWithPath: "/data/x.jsonl"), baseModel: "mlx-community/m")
    #expect(problem == .problem("line 3: not valid JSON"))
}

// MARK: - The jobs list

@MainActor @Test func theRunningJobIsListedAsSoonAsItStarts() async throws {
    let (jobs, runner, _, _) = makeJobs(env: ["FAKE_HANG": "1"])
    let job = try #require(try jobs.start(request()))
    #expect(jobs.past.first?.id == job.id && jobs.past.first?.status == "Running")  // before any progress
    jobs.cancel()
    try await waitUntil { runner.runningPIDs.isEmpty }
}

@MainActor @Test func pastJobsAreReadBackFromTheirFolders() async throws {
    let (jobs, runner, dir, _) = makeJobs()
    let done = try #require(try jobs.start(request()))
    try await waitFor("done") { done.phase == .done }
    try await waitUntil { runner.runningPIDs.isEmpty }
    // A second, older job copied in from the real recording.
    let old = dir.appendingPathComponent("jobs/j_old")
    try FileManager.default.createDirectory(at: old, withIntermediateDirectories: true)
    try FileManager.default.copyItem(at: resumedJob, to: old.appendingPathComponent("progress.jsonl"))
    try JobMeta(jobID: "j_old", baseModel: "mlx-community/Qwen2.5-0.5B-Instruct-4bit", hostName: "friend",
                datasetName: "pirate_toy.jsonl", steps: 30, createdAt: Date(timeIntervalSince1970: 0))
        .write(to: old)
    try FileManager.default.createDirectory(at: dir.appendingPathComponent("jobs/not-a-job"),
                                            withIntermediateDirectories: true)
    jobs.reload()
    #expect(JobMeta.read(from: old)?.hostName == "friend")  // job.json round-trips
    #expect(jobs.past.map(\.id) == [done.id, "j_old"])  // newest first, junk folders skipped
    let summary = try #require(jobs.past.last)
    #expect(summary.hostName == "friend" && summary.status == "Done" && summary.finalLoss == 1.5455904555046696)
    #expect(jobs.past.first?.baseModel == "mlx-community/Qwen2.5-0.5B-Instruct-4bit")

    try jobs.delete("j_old")
    #expect(jobs.past.map(\.id) == [done.id])
    #expect(!FileManager.default.fileExists(atPath: old.path))
    #expect(throws: (any Error).self) { try jobs.delete("../run") }  // never outside the jobs folder
    #expect(FileManager.default.fileExists(atPath: dir.appendingPathComponent("run").path))
}
