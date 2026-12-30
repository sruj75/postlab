//! What the Python side prints, one JSON object per line.

use std::collections::BTreeMap;
use std::path::PathBuf;

use serde::{Deserialize, Serialize};
use time::OffsetDateTime;

/// One line of the recipes' progress protocol (SPEC-recipes; fixture: spec/fixtures/progress.jsonl).
/// Unknown fields are ignored, so Python can add some without breaking the app.
#[derive(Clone, Debug, PartialEq, Deserialize)]
#[serde(tag = "event", rename_all = "snake_case")]
pub enum ProgressEvent {
    Validated {
        examples: u64,
        tokens: u64,
        truncated: u64,
    },
    /// A run from code has no steps and no examples here: only the script knows.
    Started {
        job_id: String,
        steps: Option<u32>,
        examples: Option<u64>,
        host: Option<JobHost>,
    },
    /// Opened on the host, which is busy with it until it's closed. The latest one counts.
    Session {
        session_id: String,
    },
    Step(Step),
    /// Answers that were written for a step. It comes again as more are written: the latest counts.
    Wrote(Wrote),
    Trained(Trained),
    /// The loss on examples that aren't trained on, after this many steps.
    HeldOut {
        step: u32,
        loss: f64,
    },
    /// Others that a script works out by itself, by its own names.
    Numbers {
        step: u32,
        numbers: BTreeMap<String, f64>,
    },
    Checkpoint {
        step: u32,
        path: String,
        /// `weights` to go on from, or `sampler_weights` to ask.
        kind: Option<String>,
        #[serde(default, with = "time::serde::rfc3339::option")]
        time: Option<OffsetDateTime>,
    },
    Resumed {
        from_step: u32,
    },
    /// The host paused the job (`on_battery`, `low_battery`): `Resumed` follows. Or the result doesn't
    /// fit on this Mac (`disk_full`): `Adapter` follows. Or a run from code has no Mac (`no_mac`), is
    /// on its way to another (`moving`), or its script uses its Mac for another run (`lent`): `Started`
    /// or `Moved` follows, and `why` says more.
    Waiting {
        reason: String,
        why: Option<String>,
    },
    /// A run from code goes on at another Mac. `again`: steps before `step` that were done twice.
    Moved {
        step: u32,
        again: u32,
        host: JobHost,
    },
    /// The connection is too slow to keep a copy of the run on this Mac.
    CantMove {},
    /// The adapter on its way here: at most one a second, and always one at the end.
    Download {
        done_bytes: u64,
        total_bytes: u64,
    },
    Adapter {
        dir: PathBuf,
        bytes: Option<u64>,
        seconds: Option<f64>,
    },
    Compare(Compare),
    Done(Done),
    Error {
        code: String,
        message: String,
    },
    /// Stopped by the renter's Cancel; the recipe closed its host session first.
    Cancelled {
        step: u32,
    },
}

#[derive(Clone, Debug, PartialEq, Serialize, Deserialize)]
pub struct JobHost {
    pub chip: String,
    pub memory_gb: f64,
}

#[derive(Clone, Debug, PartialEq, Deserialize)]
pub struct Step {
    pub step: u32,
    /// None: a custom loss, which only the script knows.
    pub loss: Option<f64>,
    pub tokens: u64,
    pub examples: Option<u32>,
    pub lr: f64,
    pub elapsed_s: f64,
    /// Where the time since the last step went. Only from a run from code, and a Mac that says how
    /// long it computed.
    /// Only where answers were written: no other part was going on.
    pub writing_s: Option<f64>,
    pub mac_s: Option<f64>,
    pub sending_s: Option<f64>,
    pub script_s: Option<f64>,
}

/// Which Macs did a step together. Fewer than two: why it's only one.
#[derive(Clone, Debug, PartialEq, Deserialize)]
pub struct Trained {
    pub step: u32,
    #[serde(default)]
    pub macs: Vec<MacTrained>,
    /// In this step.
    pub tokens: Option<u64>,
    /// The model is split: no Mac has all of them.
    pub of_layers: Option<u32>,
    pub seconds: Option<f64>,
    /// The first one by itself, at the speed it had.
    pub alone_s: Option<f64>,
    /// So many could hold a split model by themselves.
    pub few: Option<usize>,
    /// How long a step of theirs would take, by the plan.
    pub few_s: Option<f64>,
    /// And one of all of them.
    pub planned_s: Option<f64>,
    pub why: Option<String>,
}

#[derive(Clone, Debug, PartialEq, Deserialize)]
pub struct MacTrained {
    pub name: String,
    /// Its endpoint ID.
    pub id: Option<String>,
    /// All of them together are 1.
    pub share: f64,
    /// That it computed. None: its PostLab is too old to say.
    pub seconds: Option<f64>,
    /// From the first, up to but not with the second.
    pub layers: Option<(u32, u32)>,
    pub gb: Option<f64>,
    pub bytes_per_s: Option<f64>,
}

#[derive(Clone, Debug, PartialEq, Deserialize)]
pub struct Wrote {
    pub step: u32,
    pub answers: u32,
    pub tokens: u64,
    /// By themselves, not because they got too long.
    pub ended: u32,
    pub macs: Vec<MacWrote>,
}

#[derive(Clone, Debug, PartialEq, Deserialize)]
pub struct MacWrote {
    pub name: String,
    pub answers: u32,
    pub tokens: u64,
    pub seconds: f64,
    /// How long the newest weights took to get there. None: it had them.
    pub weights_s: Option<f64>,
}

#[derive(Clone, Debug, PartialEq, Serialize, Deserialize)]
#[cfg_attr(test, derive(ts_rs::TS), ts(export, export_to = "core.ts"))]
pub struct Compare {
    pub prompt: String,
    pub base: String,
    pub finetuned: String,
}

#[derive(Clone, Debug, PartialEq, Deserialize)]
pub struct Done {
    pub first_loss: Option<f64>,
    pub final_loss: Option<f64>,
    pub session_id: Option<String>,
    pub sampler_path: Option<String>,
}

impl ProgressEvent {
    /// None for lines that aren't part of the protocol.
    pub fn parse(line: &str) -> Option<Self> {
        serde_json::from_str(line).ok()
    }
}

/// The engine's log lines that sharing cares about (SPEC-engine: Logging).
#[derive(Clone, Debug, PartialEq, Deserialize)]
#[serde(tag = "event", rename_all = "snake_case")]
pub enum EngineEvent {
    #[serde(rename = "engine_ready")]
    Ready {
        port: u16,
    },
    /// Who this Mac is to renters, and whether they can reach it (SPEC-network).
    Network {
        endpoint_id: String,
        online: bool,
        relay: Option<String>,
    },
    /// A friend's job has come in, and its model is being downloaded or loaded.
    SessionLoading {
        #[serde(default)]
        helping: bool,
        /// None: this Mac's own.
        owner: Option<String>,
    },
    SessionLoadFailed {},
    SessionStarted {
        session: String,
        #[serde(default)]
        base_model: String,
        /// The person, by their ID. None: a program on this Mac.
        owner: Option<String>,
        /// It helps with a run on another Mac: writes answers, or trains a share.
        #[serde(default)]
        helping: bool,
    },
    TrainStep {
        session: String,
        step: u32,
        #[serde(default)]
        tokens: u64,
        loss: Option<f64>,
        #[serde(default)]
        memory_gb: f64,
    },
    CheckpointSaved {
        session: String,
        /// `weights` to carry on from, or `sampler_weights`: the finished adapter.
        kind: String,
    },
    #[serde(rename = "session_deleted", alias = "session_expired", alias = "session_unloaded")]
    SessionEnded {
        session: String,
    },
}

impl EngineEvent {
    /// None for any other event, and for lines that aren't JSON (e.g. a traceback).
    pub fn parse(line: &str) -> Option<Self> {
        serde_json::from_str(line).ok()
    }
}
