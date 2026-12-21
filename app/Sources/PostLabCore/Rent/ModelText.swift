import Foundation

/// A model's answer as display text: inline Markdown (bold, italics, code) rendered, line
/// breaks kept. Answers come from the host, so links are shown as plain text, not clickable.
public enum ModelText {
    public static func attributed(_ answer: String) -> AttributedString {
        let options = AttributedString.MarkdownParsingOptions(interpretedSyntax: .inlineOnlyPreservingWhitespace)
        var text = (try? AttributedString(markdown: answer, options: options)) ?? AttributedString(answer)
        text.link = nil
        return text
    }
}
