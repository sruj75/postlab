import Foundation

/// The pirate behavior check, exactly as SPEC-recipes defines it (and `postlab.recipes.pirate`
/// implements it): at least 2 distinct markers, on word boundaries, case-insensitive.
/// Both sides are tested against `spec/fixtures/pirate_cases.json`.
public enum Pirate {
    public static let markers = ["arr", "matey", "ahoy", "ye", "aye", "me hearties"]

    public static func isPirate(_ text: String) -> Bool {
        let chars = Array(text.lowercased())
        return markers.filter { contains(chars, word: Array($0)) }.count >= 2
    }

    /// Like regex `\bword\b`: a word character is a letter, a digit or `_` (Python's `\w`).
    static func contains(_ chars: [Character], word: [Character]) -> Bool {
        guard !word.isEmpty, chars.count >= word.count else { return false }
        func isWord(_ c: Character) -> Bool { c.isLetter || c.isNumber || c == "_" }
        for start in 0...(chars.count - word.count) where chars[start] == word[0] {
            let end = start + word.count
            guard Array(chars[start..<end]) == word else { continue }
            let before = start == 0 || !isWord(chars[start - 1])
            let after = end == chars.count || !isWord(chars[end])
            if before && after { return true }
        }
        return false
    }
}

/// The Self-test checklist: SPEC-recipes success criteria 1-3, nothing more, nothing less.
public struct SelfTestChecks: Codable, Equatable, Sendable {
    /// 1. `final_loss < first_loss × 0.6`.
    public let lossDropped: Bool
    /// 2. `<out>/adapter/` holds `adapters.safetensors` and `adapter_config.json`.
    public let adapterSaved: Bool
    /// 3. At least 4 of 5 fine-tuned answers are pirate, and at most 1 of 5 base answers.
    public let learnedBehavior: Bool
    public let finetunedPirate: Int
    public let basePirate: Int
    public let answers: Int
    public let firstLoss: Double?
    public let finalLoss: Double?

    public var passed: Bool { lossDropped && adapterSaved && learnedBehavior }

    public static let adapterFiles = ["adapters.safetensors", "adapter_config.json"]
    public static let evalPrompts = 5

    public static func evaluate(done: ProgressEvent.Done?, adapterDir: URL?,
                                answers: [ProgressEvent.Compare]) -> SelfTestChecks {
        let fm = FileManager.default
        let adapterSaved = adapterDir.map { dir in
            adapterFiles.allSatisfy { name in
                var isDir: ObjCBool = false
                return fm.fileExists(atPath: dir.appendingPathComponent(name).path, isDirectory: &isDir)
                    && !isDir.boolValue
            }
        } ?? false
        let ft = answers.filter { Pirate.isPirate($0.finetuned) }.count
        let base = answers.filter { Pirate.isPirate($0.base) }.count
        return SelfTestChecks(
            lossDropped: done.map { $0.finalLoss < $0.firstLoss * 0.6 } ?? false,
            adapterSaved: adapterSaved,
            learnedBehavior: answers.count == evalPrompts && ft >= 4 && base <= 1,
            finetunedPirate: ft, basePirate: base, answers: answers.count,
            firstLoss: done?.firstLoss, finalLoss: done?.finalLoss)
    }

    public struct Item: Equatable, Sendable {
        public let title: String
        public let passed: Bool
        public let detail: String
    }

    /// The checklist rows, with the titles from SPEC-app-shell.
    public var items: [Item] {
        let loss: String = if let firstLoss, let finalLoss {
            String(format: "%.2f → %.2f (%.0f%% lower)", firstLoss, finalLoss, (1 - finalLoss / firstLoss) * 100)
        } else { "no result" }
        return [
            Item(title: "Loss dropped by at least 40%", passed: lossDropped, detail: loss),
            Item(title: "Adapter saved", passed: adapterSaved,
                 detail: adapterSaved ? "adapters.safetensors and adapter_config.json" : "adapter files missing"),
            Item(title: "Learned the behavior (4 or more of 5)", passed: learnedBehavior,
                 detail: "Fine-tuned \(finetunedPirate) of \(answers) pirate, base \(basePirate) of \(answers)"),
        ]
    }
}
