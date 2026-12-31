//! A person's card: their Mac, and what it's called (SPEC-connections). The person signs it, and the Mac has
//! signed that it's theirs, so nobody can put somebody else's Mac on one.

use serde::{Deserialize, Serialize};

use crate::identity::{Id, Key, Signed};

const LONGEST_NAME: usize = 40;

#[derive(Clone, Debug, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Card {
    pub person: Id,
    /// The Mac's.
    pub name: String,
    /// The highest one counts.
    pub number: u64,
    pub mac: CardMac,
}

/// A Mac, with an ID for each of the two programs that others meet.
#[derive(Clone, Debug, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct CardMac {
    /// Where runs are sent.
    pub lends: Id,
    lends_proof: String,
    /// What it's known by when it uses somebody's Mac.
    pub uses: Id,
    uses_proof: String,
}

impl CardMac {
    pub fn new(person: &Id, lends: &Key, uses: &Key) -> Self {
        Self {
            lends: lends.id(),
            lends_proof: lends.sign("lending Mac", person.to_string()).signature,
            uses: uses.id(),
            uses_proof: uses.sign("using Mac", person.to_string()).signature,
        }
    }

    pub(crate) fn belongs_to(&self, person: &Id) -> bool {
        let signed = |signature: &String| Signed { text: person.to_string(), signature: signature.clone() };
        signed(&self.lends_proof).is_by(&self.lends, "lending Mac")
            && signed(&self.uses_proof).is_by(&self.uses, "using Mac")
    }
}

impl Card {
    pub fn signed(&self, person: &Key) -> Signed {
        person.sign("card", serde_json::to_string(self).expect("a card is plain data"))
    }

    /// None unless it's in order, whoever sent it.
    pub fn check(signed: &Signed) -> Option<Self> {
        let card: Self = serde_json::from_str(&signed.text).ok()?;
        let CardMac { lends, uses, .. } = card.mac;
        let all_different = lends != uses && ![lends, uses].contains(&card.person);
        let good = signed.is_by(&card.person, "card")
            && tidy_name(&card.name).as_deref() == Some(card.name.as_str())
            && all_different
            && card.mac.belongs_to(&card.person);
        good.then_some(card)
    }
}

/// A name that can be shown on one line and doesn't play tricks with the text around it.
pub fn tidy_name(name: &str) -> Option<String> {
    let tidy = one_line(name);
    (!name.chars().any(is_odd) && (1..=LONGEST_NAME).contains(&tidy.chars().count())).then_some(tidy)
}

/// What macOS calls this Mac, made into such a name.
pub fn fitting_name(name: &str) -> String {
    let plain: String = name.chars().filter(|c| !is_odd(*c)).collect();
    let short: String = one_line(&plain).chars().take(LONGEST_NAME).collect();
    tidy_name(&short).unwrap_or_else(|| "Mac".into())
}

fn one_line(name: &str) -> String {
    name.split_whitespace().collect::<Vec<_>>().join(" ")
}

fn is_odd(c: char) -> bool {
    !c.is_whitespace()
        && (c.is_control()
            || matches!(c, '\u{200b}'..='\u{200f}' | '\u{2028}'..='\u{202e}' | '\u{2060}'..='\u{206f}' | '\u{feff}'))
}
