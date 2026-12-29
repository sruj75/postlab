//! A person's card: their name and which Macs are theirs (SPEC-connections). The person signs it,
//! and every Mac on it has signed that it's theirs, so nobody can put somebody else's Mac on one.

use std::collections::HashSet;

use serde::{Deserialize, Serialize};

use crate::identity::{Id, Key, Signed};

/// As many as fit in one message.
pub const MOST_MACS: usize = 6;
const LONGEST_NAME: usize = 40;

#[derive(Clone, Debug, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Card {
    pub person: Id,
    pub name: String,
    /// The highest one counts.
    pub number: u64,
    pub macs: Vec<CardMac>,
}

/// One Mac, with an ID for each of the two programs that others meet.
#[derive(Clone, Debug, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct CardMac {
    /// Where runs are sent.
    pub lends: Id,
    lends_proof: String,
    /// What it's known by when it uses somebody's Mac.
    pub uses: Id,
    uses_proof: String,
    /// Its owner has sharing on.
    pub lending: bool,
}

impl CardMac {
    pub fn new(person: &Id, lends: &Key, uses: &Key) -> Self {
        Self {
            lends: lends.id(),
            lends_proof: lends.sign("lending Mac", person.to_string()).signature,
            uses: uses.id(),
            uses_proof: uses.sign("using Mac", person.to_string()).signature,
            lending: true,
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
        let ids = card.macs.iter().flat_map(|mac| [mac.lends, mac.uses]).chain([card.person]);
        let all_different = ids.collect::<HashSet<_>>().len() == card.macs.len() * 2 + 1;
        let good = signed.is_by(&card.person, "card")
            && tidy_name(&card.name).as_deref() == Some(card.name.as_str())
            && (1..=MOST_MACS).contains(&card.macs.len())
            && all_different
            && card.macs.iter().all(|mac| mac.belongs_to(&card.person));
        good.then_some(card)
    }
}

/// A name that can be shown on one line and doesn't play tricks with the text around it.
pub fn tidy_name(name: &str) -> Option<String> {
    let name = name.split_whitespace().collect::<Vec<_>>().join(" ");
    let plain = !name.chars().any(|c| {
        c.is_control()
            || matches!(c, '\u{200b}'..='\u{200f}' | '\u{2028}'..='\u{202e}' | '\u{2060}'..='\u{206f}' | '\u{feff}')
    });
    (plain && (1..=LONGEST_NAME).contains(&name.chars().count())).then_some(name)
}
