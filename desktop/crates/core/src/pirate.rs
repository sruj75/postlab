//! The pirate behavior check, exactly as SPEC-recipes defines it and `postlab.recipes.pirate` does
//! it: at least 2 different markers, as whole words, in any case. Both sides pass
//! `spec/fixtures/pirate_cases.json`.

pub const MARKERS: [&str; 6] = ["arr", "matey", "ahoy", "ye", "aye", "me hearties"];

pub fn is_pirate(text: &str) -> bool {
    let text = text.to_lowercase();
    MARKERS.iter().filter(|marker| contains_word(&text, marker)).count() >= 2
}

/// Like the regex `\bword\b`: a word character is a letter, a digit or `_` (Python's `\w`).
fn contains_word(text: &str, word: &str) -> bool {
    let is_word = |c: char| c.is_alphanumeric() || c == '_';
    text.match_indices(word).any(|(at, _)| {
        let before = text[..at].chars().next_back();
        let after = text[at + word.len()..].chars().next();
        !before.is_some_and(is_word) && !after.is_some_and(is_word)
    })
}
