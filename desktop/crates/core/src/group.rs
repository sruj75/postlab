//! The list of Macs that take jobs (SPEC-group): this Mac's place on it while it's shared, and the
//! others. The list is only an address book: jobs go from Mac to Mac.

use std::sync::mpsc::{self, SyncSender};
use std::sync::{Arc, Mutex};
use std::thread;
use std::time::Duration;

use serde::{Deserialize, Serialize};
use ureq::tls::{RootCerts, TlsConfig};

use crate::helpers::Changed;
use crate::keyfile;
use crate::pairing::PairingCode;
use crate::secrets::Secrets;
use crate::sync::LockExt;

/// Who this Mac is to the list. Kept for good: the list ties it to this Mac's endpoint ID.
const TOKEN_ACCOUNT: &str = "list-token";
/// The list forgets a Mac after 3 minutes of silence.
const ANNOUNCE_EVERY: Duration = Duration::from_secs(60);
/// More than the list ever holds.
const MOST_BYTES: u64 = 256 * 1024;
const MOST_MACS: usize = 200;
/// Quitting waits this long to be taken off the list.
const LEAVE_WITHIN: Duration = Duration::from_secs(2);

#[derive(Clone, Debug, PartialEq, Eq)]
pub struct ListedMac {
    /// Shown without its key.
    pub code: PairingCode,
    pub version: String,
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum ListError {
    /// The list doesn't know this Mac, and takes no new ones.
    Closed,
    /// No connection, or an answer that makes no sense.
    Failed,
}

impl ListError {
    pub fn words(self) -> &'static str {
        match self {
            Self::Closed => "PostLab isn't open to new Macs yet, so this one can't see the others.",
            Self::Failed => "Can't look for other Macs right now. The ones PostLab already knows still work.",
        }
    }
}

pub trait MacList: Send + Sync {
    /// This Mac takes jobs.
    fn announce(&self, token: &str, mac: &ListedMac) -> Result<(), ListError>;
    /// It doesn't any more.
    fn withdraw(&self, token: &str) -> Result<(), ListError>;
    fn others(&self, token: &str) -> Result<Vec<ListedMac>, ListError>;
}

/// The service in `service/`.
pub struct HttpList {
    agent: ureq::Agent,
    url: String,
}

#[derive(Serialize, Deserialize)]
struct Entry {
    endpoint_id: String,
    key: String,
    version: String,
}

impl Entry {
    /// None unless it's exactly what a PostLab would have sent.
    fn checked(self) -> Option<ListedMac> {
        let code = PairingCode { endpoint_id: self.endpoint_id, key: self.key };
        let version = self.version;
        let plain = version.len() <= 14 && version.bytes().all(|b| b.is_ascii_digit() || b == b'.');
        (plain && PairingCode::check(&code.text()).as_ref() == Ok(&code)).then_some(ListedMac { code, version })
    }
}

impl HttpList {
    pub fn new(url: &str) -> Self {
        // Deprecated for having no post-quantum key exchange. The updater uses it as well, and the
        // other one needs a C build.
        #[allow(deprecated)]
        let ring = rustls::crypto::ring::default_provider();
        let tls = TlsConfig::builder()
            .unversioned_rustls_crypto_provider(Arc::new(ring))
            .root_certs(RootCerts::PlatformVerifier)
            .build();
        let agent = ureq::Agent::config_builder()
            .timeout_global(Some(Duration::from_secs(5)))
            .http_status_as_error(false)
            .max_redirects(0)
            .tls_config(tls)
            .build();
        Self { agent: agent.into(), url: format!("{}/v1/macs", url.trim_end_matches('/')) }
    }
}

fn bearer(token: &str) -> String {
    format!("Bearer {token}")
}

fn judged(answer: Result<ureq::http::Response<ureq::Body>, ureq::Error>) -> Result<ureq::Body, ListError> {
    let answer = answer.map_err(|_| ListError::Failed)?;
    match answer.status().as_u16() {
        200..300 => Ok(answer.into_body()),
        403 => Err(ListError::Closed),
        _ => Err(ListError::Failed),
    }
}

impl MacList for HttpList {
    fn announce(&self, token: &str, mac: &ListedMac) -> Result<(), ListError> {
        let ListedMac { code, version } = mac.clone();
        let entry = Entry { endpoint_id: code.endpoint_id, key: code.key, version };
        judged(self.agent.put(&self.url).header("Authorization", bearer(token)).send_json(entry)).map(drop)
    }

    fn withdraw(&self, token: &str) -> Result<(), ListError> {
        judged(self.agent.delete(&self.url).header("Authorization", bearer(token)).call()).map(drop)
    }

    fn others(&self, token: &str) -> Result<Vec<ListedMac>, ListError> {
        #[derive(Deserialize)]
        struct Listed {
            macs: Vec<Entry>,
        }
        let mut body = judged(self.agent.get(&self.url).header("Authorization", bearer(token)).call())?;
        let listed: Listed = body.with_config().limit(MOST_BYTES).read_json().map_err(|_| ListError::Failed)?;
        Ok(listed.macs.into_iter().take(MOST_MACS).filter_map(Entry::checked).collect())
    }
}

/// What others should know about this Mac.
#[derive(Clone, Debug, Default, PartialEq, Eq)]
pub enum Offer {
    #[default]
    Nothing,
    /// Shared, but not reachable at the moment: whatever the list says may stay.
    Unsettled,
    Jobs(PairingCode),
}

pub struct Group(Arc<Inner>);

struct Inner {
    /// None in a build that wasn't given one: every Mac is then paired by hand.
    list: Option<Arc<dyn MacList>>,
    keys: Arc<dyn Secrets>,
    version: String,
    changed: Changed,
    state: Mutex<State>,
    token: Mutex<Option<String>>,
    /// Held while the list is told something, so it hears things in order.
    telling: Mutex<()>,
    wake: SyncSender<()>,
}

#[derive(Default)]
struct State {
    offer: Offer,
    /// PostLab is quitting: what this Mac offers no longer matters.
    left: bool,
    /// The list has this Mac, as far as we know.
    listed: bool,
    problem: Option<ListError>,
}

impl Group {
    pub fn new(list: Option<Arc<dyn MacList>>, keys: Arc<dyn Secrets>, version: &str, changed: Changed) -> Self {
        Self::with_pace(list, keys, version, changed, ANNOUNCE_EVERY)
    }

    pub fn with_pace(
        list: Option<Arc<dyn MacList>>,
        keys: Arc<dyn Secrets>,
        version: &str,
        changed: Changed,
        every: Duration,
    ) -> Self {
        let (wake, woken) = mpsc::sync_channel(1);
        let (state, token, telling) = Default::default();
        let inner = Arc::new(Inner { list, keys, version: version.into(), changed, state, token, telling, wake });
        let weak = Arc::downgrade(&inner);
        thread::spawn(move || {
            while woken.recv_timeout(every) != Err(mpsc::RecvTimeoutError::Disconnected) {
                let Some(inner) = weak.upgrade() else { return };
                inner.tell();
            }
        });
        Self(inner)
    }

    /// Whether this copy of PostLab has a list at all.
    pub fn is_active(&self) -> bool {
        self.0.list.is_some()
    }

    /// The list hears of a change right away, and otherwise every minute that this Mac is there.
    pub fn offer(&self, offer: Offer) {
        let changed = {
            let mut state = self.0.state.locked();
            !state.left && std::mem::replace(&mut state.offer, offer.clone()) != offer
        };
        if changed {
            let _ = self.0.wake.try_send(());
        }
    }

    /// The other Macs that take jobs. None if the list can't be read: nothing is known then.
    pub fn others(&self) -> Option<Vec<ListedMac>> {
        let list = self.0.list.as_ref()?;
        let others = self.0.token().and_then(|token| list.others(&token));
        self.0.heard(others.as_ref().err().copied());
        others.ok()
    }

    pub fn problem(&self) -> Option<ListError> {
        self.0.state.locked().problem
    }

    /// PostLab is quitting: no more jobs. Doesn't wait long for a slow network.
    pub fn leave(&self) {
        {
            let mut state = self.0.state.locked();
            (state.left, state.offer) = (true, Offer::Nothing);
        }
        let (done, left) = mpsc::channel();
        let inner = self.0.clone();
        thread::spawn(move || {
            inner.tell();
            let _ = done.send(());
        });
        let _ = left.recv_timeout(LEAVE_WITHIN);
    }
}

impl Inner {
    fn token(&self) -> Result<String, ListError> {
        let mut known = self.token.locked();
        if known.is_none() {
            let kept = self.keys.get(TOKEN_ACCOUNT).map_err(|_| ListError::Failed)?.filter(|kept| !kept.is_empty());
            let token = match kept {
                Some(token) => token,
                None => {
                    let token = keyfile::generate();
                    self.keys.set(TOKEN_ACCOUNT, &token).map_err(|_| ListError::Failed)?;
                    token
                }
            };
            *known = Some(token);
        }
        known.clone().ok_or(ListError::Failed)
    }

    fn tell(&self) {
        let Some(list) = &self.list else { return };
        let _telling = self.telling.locked();
        let (offer, listed) = {
            let state = self.state.locked();
            (state.offer.clone(), state.listed)
        };
        let result = match offer {
            Offer::Jobs(code) => {
                let mac = ListedMac { code, version: self.version.clone() };
                // Also when it fails: it may have arrived.
                self.state.locked().listed = true;
                self.token().and_then(|token| list.announce(&token, &mac))
            }
            Offer::Nothing if listed => {
                let gone = self.token().and_then(|token| list.withdraw(&token));
                self.state.locked().listed = gone.is_err();
                gone
            }
            Offer::Nothing | Offer::Unsettled => return,
        };
        self.heard(result.err());
    }

    fn heard(&self, problem: Option<ListError>) {
        let before = std::mem::replace(&mut self.state.locked().problem, problem);
        if before != problem {
            (self.changed)();
        }
    }
}
