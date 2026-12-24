import Foundation
import Testing
@testable import PostLabCore

// MARK: - Key files

func mode(of url: URL) throws -> Int {
    (try FileManager.default.attributesOfItem(atPath: url.path)[.posixPermissions] as? NSNumber)?
        .intValue ?? -1
}

@Test func keyFilesAre0600InsideA0700Folder() throws {
    let dir = try scratchDir().appendingPathComponent("run")
    let url = try KeyFile.write("k-1234567890abcdef", in: dir)
    #expect(try mode(of: url) == 0o600)
    #expect(try mode(of: dir) == 0o700)
    #expect(try String(contentsOf: url, encoding: .utf8) == "k-1234567890abcdef")
}

@Test func keyFileIsDeletedAfterTheChildExits() async throws {
    let dir = try scratchDir().appendingPathComponent("run")
    let key = try KeyFile.write(KeyFile.generate(), in: dir)
    // The child sees the file and its mode while it runs.
    var cmd = Command(executable: URL(fileURLWithPath: "/bin/sh"),
                      arguments: ["-c", "stat -f %Lp '\(key.path)'"], environment: ["PATH": "/usr/bin:/bin"])
    cmd.deleteAfterExit = [key]
    var lines: [String] = []
    for try await line in ProcessRunner().lines(cmd) { lines.append(line) }
    #expect(lines == ["600"])
    #expect(!FileManager.default.fileExists(atPath: key.path))
}

@Test func keyFileIsDeletedWhenTheChildFails() async throws {
    let dir = try scratchDir().appendingPathComponent("run")
    let key = try KeyFile.write(KeyFile.generate(), in: dir)
    var cmd = emitCommand(exit: 2)
    cmd.deleteAfterExit = [key]
    await #expect(throws: ProcessFailure.self) { for try await _ in ProcessRunner().lines(cmd) {} }
    #expect(!FileManager.default.fileExists(atPath: key.path))
}

@Test func keyFileIsDeletedWhenTheChildIsStopped() async throws {
    let dir = try scratchDir().appendingPathComponent("run")
    let key = try KeyFile.write(KeyFile.generate(), in: dir)
    var cmd = emitCommand(env: ["STEP_DELAY": "5"])
    cmd.deleteAfterExit = [key]
    let runner = ProcessRunner()
    let task = Task { for try await _ in runner.lines(cmd) {} }
    try await waitUntil { runner.runningPIDs.count == 1 }
    #expect(FileManager.default.fileExists(atPath: key.path))
    task.cancel()
    try await waitUntil { !FileManager.default.fileExists(atPath: key.path) }
}

@Test func keyFileIsDeletedWhenLaunchFails() async throws {
    let dir = try scratchDir().appendingPathComponent("run")
    let key = try KeyFile.write(KeyFile.generate(), in: dir)
    var cmd = Command(executable: URL(fileURLWithPath: "/nonexistent/python"), arguments: [])
    cmd.deleteAfterExit = [key]
    await #expect(throws: ProcessFailure.self) { for try await _ in ProcessRunner().lines(cmd) {} }
    #expect(!FileManager.default.fileExists(atPath: key.path))
}

@Test func sweepRemovesLeftoverKeyFilesOnly() throws {
    let dir = try scratchDir().appendingPathComponent("run")
    let key = try KeyFile.write(KeyFile.generate(), in: dir)
    let other = dir.appendingPathComponent("selftest-job", isDirectory: true)
    try FileManager.default.createDirectory(at: other, withIntermediateDirectories: true)
    KeyFile.sweep(in: dir)
    #expect(!FileManager.default.fileExists(atPath: key.path))
    #expect(FileManager.default.fileExists(atPath: other.path))
    KeyFile.sweep(in: dir.appendingPathComponent("missing"))  // no folder: nothing to do
}

@Test func generatedKeysAreLongAndUnique() {
    let a = KeyFile.generate(), b = KeyFile.generate()
    #expect(a != b)
    #expect(a.count >= 43)
    #expect(a.allSatisfy { $0.isLetter || $0.isNumber || $0 == "-" || $0 == "_" })
}

// MARK: - Merged stderr (setup logs)

@Test func mergedStderrArrivesInTheLineStream() async throws {
    var cmd = emitCommand()
    cmd.mergeStderr = true
    var lines: [String] = []
    for try await line in ProcessRunner().lines(cmd) { lines.append(line) }
    #expect(lines.contains("something went wrong"))
    #expect(lines.first == #"{"n":1}"#)
}

// MARK: - Keychain

@Test func keychainStoresReplacesAndDeletesASecret() throws {
    let keychain = Keychain(service: "com.srujan.postlab.tests.\(UUID().uuidString)")
    defer { try? keychain.delete("host-key") }
    #expect(try keychain.get("host-key") == nil)
    try keychain.set("first-secret-value", for: "host-key")
    #expect(try keychain.get("host-key") == "first-secret-value")
    try keychain.set("second-secret-value", for: "host-key")
    #expect(try keychain.get("host-key") == "second-secret-value")
    #expect(try keychain.get("renter-key") == nil)
    try keychain.delete("host-key")
    #expect(try keychain.get("host-key") == nil)
    try keychain.delete("host-key")  // deleting a missing item is fine
}

@Test func keychainServicesAreSeparate() throws {
    let a = Keychain(service: "com.srujan.postlab.tests.\(UUID().uuidString)")
    let b = Keychain(service: "com.srujan.postlab.tests.\(UUID().uuidString)")
    defer { try? a.delete("k") }
    try a.set("only-in-a-123456", for: "k")
    #expect(try b.get("k") == nil)
}

@Test func theAppKeychainServiceIsTheBundleID() {
    #expect(Keychain().service == "com.srujan.postlab")
}
