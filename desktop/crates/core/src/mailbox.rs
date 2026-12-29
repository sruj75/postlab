//! Carries `connections`' letters: straight to the other Mac if it's there, else through the
//! service's mailboxes, and fetches what's in ours (SPEC-connections: The service). The service only
//! delays or loses things at worst; what a message means is decided in `connections`.

use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::mpsc::{self, RecvTimeoutError, SyncSender};
use std::sync::{Arc, Mutex};
use std::thread;
use std::time::Duration;

use base64::Engine;
use base64::engine::general_purpose::STANDARD as BASE64;
use serde::Deserialize;
use serde_json::json;
use sha2::{Digest, Sha256};
use ureq::tls::{RootCerts, TlsConfig};

use crate::connections::{Connections, Letter, Mailbox, Problem};
use crate::helpers::Changed;
use crate::sync::LockExt;

const LOOK_EVERY: Duration = Duration::from_secs(5 * 60);
/// While the Connections page is open: somebody may be waiting for somebody.
const LOOK_EVERY_WATCHED: Duration = Duration::from_secs(10);
/// All that can wait in a mailbox, sealed and in base64.
const MOST_BYTES: u64 = 2 * 1024 * 1024;
/// An answer can lead to a letter, which can change what may come in; more rounds than that is a loop.
const MOST_ROUNDS: usize = 4;

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum MailError {
    /// Their link has ended, or the connection has.
    Ended,
    /// The service doesn't have our mailbox (any more).
    NoMailbox,
    /// This Mac's clock is wrong, so its signatures don't count.
    Clock,
    /// No connection, a full mailbox, or an answer that makes no sense.
    Failed,
}

impl MailError {
    /// Under the link, while nobody new can be connected.
    pub fn words(self) -> &'static str {
        match self {
            Self::Clock => "This Mac's clock is wrong, so nobody new can connect. Set it in System Settings.",
            Self::Ended | Self::NoMailbox | Self::Failed => {
                "Nobody new can connect right now. PostLab keeps trying. The people you're connected with aren't affected."
            }
        }
    }
}

/// Where people who aren't connected yet leave requests, and the page behind their links.
#[derive(Clone)]
pub struct Service {
    pub office: Arc<dyn PostOffice>,
    /// Without what comes after the `#`.
    pub page: String,
}

impl Service {
    /// The one in `service/`.
    pub fn at(url: &str) -> Self {
        let url = url.trim_end_matches('/');
        Self { office: Arc::new(HttpOffice::new(url)), page: format!("{url}/connect") }
    }
}

pub trait PostOffice: Send + Sync {
    /// Makes our mailbox if there isn't one, and says what may come in.
    fn open(&self, mailbox: &Mailbox) -> Result<(), MailError>;
    /// What's waiting, each with its number.
    fn waiting(&self, mailbox: &Mailbox) -> Result<Vec<(u64, Vec<u8>)>, MailError>;
    /// Everything up to this number has been read.
    fn fetched(&self, mailbox: &Mailbox, through: u64) -> Result<(), MailError>;
    fn leave(&self, letter: &Letter) -> Result<(), MailError>;
}

/// Brings a letter to one of the person's Macs without the service. False: none could be reached.
pub type Direct = Arc<dyn Fn(&Letter) -> bool + Send + Sync>;

pub struct Mail(Arc<Inner>);

struct Inner {
    connections: Arc<Connections>,
    office: Arc<dyn PostOffice>,
    direct: Direct,
    changed: Changed,
    /// The link and stamps the service was last told.
    told: Mutex<Option<(String, Vec<String>)>>,
    problem: Mutex<Option<MailError>>,
    watched: AtomicBool,
    wake: SyncSender<()>,
}

impl Mail {
    pub fn new(connections: Arc<Connections>, office: Arc<dyn PostOffice>, direct: Direct, changed: Changed) -> Self {
        let (wake, woken) = mpsc::sync_channel(1);
        let (told, problem, watched) = Default::default();
        let inner = Arc::new(Inner { connections, office, direct, changed, told, problem, watched, wake });
        let weak = Arc::downgrade(&inner);
        thread::spawn(move || {
            loop {
                let Some(inner) = weak.upgrade() else { return };
                inner.deliver();
                let every = if inner.watched.load(Ordering::Relaxed) { LOOK_EVERY_WATCHED } else { LOOK_EVERY };
                drop(inner);
                if woken.recv_timeout(every) == Err(RecvTimeoutError::Disconnected) {
                    return;
                }
            }
        });
        Self(inner)
    }

    /// Something was written, or somebody wants to know now.
    pub fn look(&self) {
        let _ = self.0.wake.try_send(());
    }

    /// The Connections page was opened or closed.
    pub fn watch(&self, watched: bool) {
        if self.0.watched.swap(watched, Ordering::Relaxed) != watched && watched {
            self.look();
        }
    }

    /// The service knows the current link. Until then it turns away whoever has it.
    pub fn link_works(&self) -> bool {
        self.told_about(|mailbox, link, _| link == mailbox.link)
    }

    /// The same for the link that adds another Mac.
    pub fn mac_link_works(&self) -> bool {
        self.told_about(|mailbox, _, stamps| mailbox.stamps.iter().all(|stamp| stamps.contains(stamp)))
    }

    fn told_about(&self, enough: impl Fn(&Mailbox, &str, &[String]) -> bool) -> bool {
        let told = self.0.told.locked().clone();
        let mailbox = self.0.connections.mailbox().ok().flatten();
        mailbox.is_some_and(|mailbox| told.is_some_and(|(link, stamps)| enough(&mailbox, &link, &stamps)))
    }

    /// Why nothing can be sent or fetched right now.
    pub fn problem(&self) -> Option<MailError> {
        *self.0.problem.locked()
    }
}

impl Inner {
    fn deliver(&self) {
        let mut result = Ok(());
        for _ in 0..MOST_ROUNDS {
            match self.round() {
                Ok(true) => {}
                Ok(false) => break,
                Err(e) => {
                    result = Err(e);
                    break;
                }
            }
        }
        let problem = result.err();
        if std::mem::replace(&mut *self.problem.locked(), problem) != problem {
            (self.changed)();
        }
    }

    /// True if there may be more to do.
    fn round(&self) -> Result<bool, MailError> {
        // Whoever is there gets it without the service, also when that is down.
        for letter in self.connections.letters() {
            if !letter.asks && (self.direct)(&letter) {
                self.connections.letter_done(&letter, false);
            }
        }
        let Ok(Some(mailbox)) = self.connections.mailbox() else { return Ok(false) };
        let rules = (mailbox.link.clone(), mailbox.stamps.clone());
        // First, so the answers to what's sent next can come in.
        if self.told.locked().as_ref() != Some(&rules) {
            self.office.open(&mailbox)?;
            *self.told.locked() = Some(rules.clone());
        }
        let mut result = Ok(());
        for letter in self.connections.letters() {
            match self.office.leave(&letter) {
                Ok(()) => self.connections.letter_done(&letter, false),
                Err(MailError::Ended) => self.connections.letter_done(&letter, true),
                Err(e) => result = Err(e), // maybe only their mailbox is full
            }
        }
        let waiting = match self.office.waiting(&mailbox) {
            Err(MailError::NoMailbox) => {
                *self.told.locked() = None;
                return Ok(true);
            }
            waiting => waiting?,
        };
        let mut through = None;
        for (number, sealed) in &waiting {
            match self.connections.receive(sealed) {
                Err(Problem::Keys(_)) => break, // it can't be read right now, so it stays
                _ => through = Some(*number),
            }
        }
        if let Some(through) = through {
            self.office.fetched(&mailbox, through)?;
        }
        result?;
        let now = self.connections.mailbox().ok().flatten();
        Ok(!self.connections.letters().is_empty() || now.is_some_and(|now| (now.link, now.stamps) != rules))
    }
}

/// The service in `service/`.
pub struct HttpOffice {
    agent: ureq::Agent,
    url: String,
}

impl HttpOffice {
    pub fn new(url: &str) -> Self {
        Self { agent: agent(), url: url.trim_end_matches('/').into() }
    }

    fn judged(answer: Result<ureq::http::Response<ureq::Body>, ureq::Error>) -> Result<ureq::Body, MailError> {
        let answer = answer.map_err(|_| MailError::Failed)?;
        match answer.status().as_u16() {
            200..300 => Ok(answer.into_body()),
            401 => Err(MailError::Clock),
            403 => Err(MailError::Ended),
            404 => Err(MailError::NoMailbox),
            _ => Err(MailError::Failed),
        }
    }
}

/// For the service only: hosts are reached through `link`.
pub(crate) fn agent() -> ureq::Agent {
    // Deprecated for having no post-quantum key exchange. The updater uses it as well, and the
    // other one needs a C build.
    #[allow(deprecated)]
    let ring = rustls::crypto::ring::default_provider();
    let tls = TlsConfig::builder()
        .unversioned_rustls_crypto_provider(Arc::new(ring))
        .root_certs(RootCerts::PlatformVerifier)
        .build();
    let config = ureq::Agent::config_builder()
        .timeout_global(Some(Duration::from_secs(5)))
        .http_status_as_error(false)
        .max_redirects(0)
        .tls_config(tls)
        .build();
    config.into()
}

fn path(mailbox: &crate::identity::Id) -> String {
    format!("/v1/mailboxes/{mailbox}")
}

/// Good for exactly this request, for a few minutes.
fn authorization(mailbox: &Mailbox, method: &str, path: &str, body: &[u8]) -> String {
    let time = time::OffsetDateTime::now_utc().unix_timestamp();
    let hash: String = Sha256::digest(body).iter().map(|byte| format!("{byte:02x}")).collect();
    format!("PostLab {time}.{}", mailbox.sign(&format!("{method} {path} {time} {hash}")))
}

impl PostOffice for HttpOffice {
    fn open(&self, mailbox: &Mailbox) -> Result<(), MailError> {
        let (path, body) = (path(&mailbox.id()), json!({"link": mailbox.link, "stamps": mailbox.stamps}).to_string());
        let signed = authorization(mailbox, "PUT", &path, body.as_bytes());
        let request = self.agent.put(format!("{}{path}", self.url)).header("Authorization", signed);
        Self::judged(request.send(body.as_str())).map(drop)
    }

    fn waiting(&self, mailbox: &Mailbox) -> Result<Vec<(u64, Vec<u8>)>, MailError> {
        #[derive(Deserialize)]
        struct Waiting {
            messages: Vec<Message>,
        }
        #[derive(Deserialize)]
        struct Message {
            id: u64,
            sealed: String,
        }
        let path = path(&mailbox.id());
        let signed = authorization(mailbox, "GET", &path, b"");
        let mut body =
            Self::judged(self.agent.get(format!("{}{path}", self.url)).header("Authorization", signed).call())?;
        let waiting: Waiting = body.with_config().limit(MOST_BYTES).read_json().map_err(|_| MailError::Failed)?;
        // One that's garbled can't be meant for us, but it still has to go.
        Ok(waiting.messages.into_iter().map(|m| (m.id, BASE64.decode(m.sealed).unwrap_or_default())).collect())
    }

    fn fetched(&self, mailbox: &Mailbox, through: u64) -> Result<(), MailError> {
        let path = format!("{}?through={through}", path(&mailbox.id()));
        let signed = authorization(mailbox, "DELETE", &path, b"");
        Self::judged(self.agent.delete(format!("{}{path}", self.url)).header("Authorization", signed).call()).map(drop)
    }

    fn leave(&self, letter: &Letter) -> Result<(), MailError> {
        let request = self.agent.post(format!("{}{}", self.url, path(&letter.to)));
        let request = request.header("Authorization", format!("Bearer {}", letter.pass));
        match Self::judged(request.send(&letter.bytes()[..])).map(drop) {
            Err(MailError::NoMailbox) => Err(MailError::Failed),
            left => left,
        }
    }
}
