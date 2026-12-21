import Foundation
import Testing
@testable import PostLabCore

// MARK: - Model answers shown in Try it and the compare grid

@Test func boldInAnAnswerIsRenderedNotShownAsAsterisks() {
    let text = ModelText.attributed("1. **Choose a Cup:** any")
    #expect(String(text.characters) == "1. Choose a Cup: any")
    let bold = text.runs.filter { $0.inlinePresentationIntent?.contains(.stronglyEmphasized) == true }
    #expect(bold.map { String(text[$0.range].characters) } == ["Choose a Cup:"])
}

@Test func lineBreaksInAnAnswerAreKept() {
    #expect(String(ModelText.attributed("To make tea:\n\n1. Boil\n   - water").characters)
            == "To make tea:\n\n1. Boil\n   - water")
}

@Test func linksInAnAnswerAreNotClickable() {
    let text = ModelText.attributed("See [the map](https://example.com) and <https://example.org>")
    #expect(String(text.characters) == "See the map and https://example.org")
    #expect(text.runs.allSatisfy { $0.link == nil })
}
