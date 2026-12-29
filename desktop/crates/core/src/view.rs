//! What the page is sent: everything it shows, ready to draw, with no keys and no way to the
//! files. `cargo test` writes these as TypeScript to `ui/src/core.ts`.

use serde::Serialize;

use crate::app::Ask;
use crate::events::Compare;
use crate::jobs::TrainSettings;
use crate::selftest::CheckRow;
use crate::settings::Page;
use crate::tryit::Exchange;
use crate::window::Screen;

/// One part of what's shown, sent when it has changed.
#[derive(Clone, Debug, PartialEq, Serialize)]
#[cfg_attr(test, derive(ts_rs::TS), ts(export, export_to = "core.ts"))]
#[serde(tag = "part", content = "view", rename_all = "camelCase")]
pub enum Part {
    App(AppView),
    Hosts(Vec<HostView>),
    Draft(DraftView),
    Jobs(Vec<JobRow>),
    /// The open job; None shows the list.
    Job(Option<Box<JobView>>),
    Chat(Option<ChatView>),
    Share(ShareView),
    SelfTest(SelfTestView),
    /// For the menu bar, not the page.
    #[cfg_attr(test, ts(skip))]
    Menu(MenuView),
}

#[derive(Clone, Debug, PartialEq, Serialize)]
pub struct MenuView {
    /// Of sharing, in words.
    pub state: String,
    pub own_job: Option<String>,
    pub can_share: bool,
    pub sharing: bool,
    pub has_code: bool,
    pub friends_job: bool,
    /// The one word worth seeing without opening the menu.
    pub beside_icon: Option<&'static str>,
}

/// Good, worth a look, or wrong. Always next to words that say the same.
#[derive(Clone, Copy, Debug, PartialEq, Eq, Serialize)]
#[cfg_attr(test, derive(ts_rs::TS), ts(export, export_to = "core.ts"))]
#[serde(rename_all = "camelCase")]
pub enum Tone {
    Plain,
    Good,
    Warn,
    Bad,
}

#[derive(Clone, Debug, PartialEq, Serialize)]
#[cfg_attr(test, derive(ts_rs::TS), ts(export, export_to = "core.ts"))]
#[serde(rename_all = "camelCase")]
pub struct AppView {
    pub screen: Screen,
    pub page: Page,
    pub advanced: bool,
    pub version: String,
    /// The badges of the navigation.
    pub job_running: bool,
    pub share_badge: Option<&'static str>,
    pub self_test_running: bool,
    pub setup: Option<SetupView>,
    /// This copy of PostLab can't work, and why.
    pub broken: Option<String>,
    /// A question asked from the menu bar.
    pub ask: Option<Ask>,
    /// PostLab finds other Macs by itself. Otherwise each is paired by hand.
    pub finds_macs: bool,
    /// Why it can't right now.
    pub list_problem: Option<&'static str>,
    pub scripts: ScriptsView,
    /// A new version is being put in place, and PostLab restarts in a moment.
    pub updating: bool,
    pub update: Option<UpdateView>,
}

/// Where people's own code reaches PostLab.
#[derive(Clone, Debug, PartialEq, Serialize)]
#[cfg_attr(test, derive(ts_rs::TS), ts(export, export_to = "core.ts"))]
#[serde(rename_all = "camelCase")]
pub struct ScriptsView {
    pub url: String,
    pub ready: bool,
    pub problem: Option<String>,
    /// The command that puts PostLab in the user's own Python.
    pub install: String,
}

/// A new version that's here and waits.
#[derive(Clone, Debug, PartialEq, Serialize)]
#[cfg_attr(test, derive(ts_rs::TS), ts(export, export_to = "core.ts"))]
#[serde(rename_all = "camelCase")]
pub struct UpdateView {
    pub version: String,
    /// What it waits for, or what went wrong.
    pub text: String,
    /// **Update now** works.
    pub can: bool,
}

#[derive(Clone, Debug, PartialEq, Serialize)]
#[cfg_attr(test, derive(ts_rs::TS), ts(export, export_to = "core.ts"))]
#[serde(rename_all = "camelCase")]
pub struct SetupView {
    pub titles: Vec<String>,
    /// The step that runs, or failed.
    pub step: u32,
    pub problem: Option<String>,
    /// The newest output, a few lines while it runs and all we kept once it failed.
    pub lines: Vec<String>,
    pub log: String,
}

#[derive(Clone, Debug, PartialEq, Serialize)]
#[cfg_attr(test, derive(ts_rs::TS), ts(export, export_to = "core.ts"))]
#[serde(rename_all = "camelCase")]
pub struct HostView {
    pub id: String,
    pub name: String,
    /// As the renter named it; None when it's called by its chip and memory.
    pub given_name: Option<String>,
    pub status: &'static str,
    pub tone: Tone,
    /// Why it's not available and what to do, in words; None when there's nothing to say.
    pub advice: Option<String>,
    pub can_take_jobs: bool,
    pub needs_pairing: bool,
    /// It came by itself, and goes when it stops taking jobs.
    pub listed: bool,
    pub specs: Option<HostSpecs>,
    pub path: Option<PathView>,
    pub endpoint_id: Option<String>,
    /// Our own done job that still holds it.
    pub held_by: Option<String>,
}

#[derive(Clone, Debug, PartialEq, Serialize)]
#[cfg_attr(test, derive(ts_rs::TS), ts(export, export_to = "core.ts"))]
#[serde(rename_all = "camelCase")]
pub struct HostSpecs {
    pub chip: String,
    pub memory_gb: f64,
    pub max_model_gb: f64,
    pub macos: String,
    pub engine: String,
    pub on_battery: bool,
}

#[derive(Clone, Debug, PartialEq, Serialize)]
#[cfg_attr(test, derive(ts_rs::TS), ts(export, export_to = "core.ts"))]
#[serde(rename_all = "camelCase")]
pub struct PathView {
    /// Through a relay, so slower; otherwise straight to the other Mac.
    pub relay: bool,
    pub rtt_ms: Option<f64>,
}

/// New fine-tune, as filled in so far.
#[derive(Clone, Debug, PartialEq, Serialize)]
#[cfg_attr(test, derive(ts_rs::TS), ts(export, export_to = "core.ts"))]
#[serde(rename_all = "camelCase")]
pub struct DraftView {
    /// Where it would go now.
    pub host_id: Option<String>,
    /// PostLab picks the Mac; otherwise it was picked by hand.
    pub any: bool,
    /// Each Mac that can't take this job, and why.
    pub why_not: Vec<String>,
    pub base_model: String,
    pub models: Vec<ModelView>,
    pub dataset: Option<DatasetView>,
    pub settings: TrainSettings,
    /// Something was changed that Basic doesn't show.
    pub custom: bool,
    /// Why Train is off, in the order the page asks.
    pub missing: Option<&'static str>,
    pub problem: Option<String>,
}

#[derive(Clone, Debug, PartialEq, Serialize)]
#[cfg_attr(test, derive(ts_rs::TS), ts(export, export_to = "core.ts"))]
#[serde(rename_all = "camelCase")]
pub struct ModelView {
    pub id: &'static str,
    pub name: &'static str,
    pub about_gb: u32,
    pub fits: bool,
    /// By us, on a real Mac.
    pub tested: bool,
    pub licence: &'static str,
}

#[derive(Clone, Debug, PartialEq, Serialize)]
#[cfg_attr(test, derive(ts_rs::TS), ts(export, export_to = "core.ts"))]
#[serde(rename_all = "camelCase")]
pub struct DatasetView {
    pub name: String,
    pub checking: bool,
    pub ok: bool,
    /// The counts, or the first problem.
    pub result: Option<String>,
}

#[derive(Clone, Debug, PartialEq, Serialize)]
#[cfg_attr(test, derive(ts_rs::TS), ts(export, export_to = "core.ts"))]
#[serde(rename_all = "camelCase")]
pub struct JobRow {
    pub id: String,
    pub model: String,
    pub dataset: String,
    pub host: String,
    /// Milliseconds since 1970, as JavaScript counts.
    pub created_at: f64,
    pub status: &'static str,
    pub tone: Tone,
    pub step: u32,
    /// The latest.
    pub loss: Option<f64>,
    /// The loss so far, in at most 40 points.
    pub curve: Vec<f64>,
    /// Done, but its data is still on the host.
    pub unfinished: bool,
    /// From the user's own code, and what the script calls itself.
    pub is_code: bool,
    /// That code is one of PostLab's recipes.
    pub is_recipe: bool,
    pub name: Option<String>,
}

#[derive(Clone, Debug, PartialEq, Serialize)]
#[cfg_attr(test, derive(ts_rs::TS), ts(export, export_to = "core.ts"))]
#[serde(rename_all = "camelCase")]
pub struct JobView {
    pub id: String,
    pub model: String,
    pub dataset: String,
    pub host_name: String,
    /// The host as it is now, if it's still paired.
    pub host_id: Option<String>,
    pub created_at: f64,
    pub running: bool,
    pub cancelling: bool,
    pub done: bool,
    pub status: &'static str,
    pub tone: Tone,
    /// "Step 12 of 100", or how much of the adapter has arrived.
    pub progress: String,
    pub step: u32,
    pub total_steps: Option<u32>,
    pub examples: Option<u32>,
    /// Step and loss.
    pub points: Vec<(u32, f64)>,
    /// The same, on examples that aren't trained on.
    pub held_out: Vec<(u32, f64)>,
    pub checkpoints: Vec<u32>,
    /// Where it was carried on after a break, or where it was cut off.
    pub resumed_from: Option<u32>,
    pub cut_at: Option<u32>,
    pub numbers: Vec<NumberView>,
    pub time: Option<TimeView>,
    pub saved: Vec<SavedView>,
    pub first_loss: Option<f64>,
    pub loss: Option<f64>,
    pub trend: &'static str,
    pub trend_tone: Tone,
    pub tokens_per_second: Option<f64>,
    pub seconds_left: Option<f64>,
    /// How long training took so far, by the host's clock.
    pub seconds: Option<f64>,
    /// 0 to 1, while the adapter downloads.
    pub downloaded: Option<f64>,
    /// What to know while it runs, e.g. that it carried on after a restart.
    pub notes: Vec<String>,
    pub failure: Option<Failure>,
    pub answers: Vec<Compare>,
    /// As far as it was written down: older jobs don't say everything.
    pub settings: JobSettings,
    pub session_id: Option<String>,
    pub has_adapter: bool,
    /// From the user's own code, and what the script calls itself.
    pub is_code: bool,
    pub name: Option<String>,
    /// One of PostLab's recipes, and its run's ID in the command line.
    pub recipe_run: Option<String>,
    /// Cut off or stopped, and what Continue would do or why it can't.
    pub carry_on: Option<CarryOnView>,
    pub seed: Option<f64>,
    /// "65 MB in 15 s".
    pub download: Option<String>,
    pub result: Option<HeldView>,
}

/// One number over the steps: `loss`, `lr`, `tokens`, `examples`, `secondsPerStep`, `tokensPerSecond`, or the
/// script's own name for it.
#[derive(Clone, Debug, PartialEq, Serialize)]
#[cfg_attr(test, derive(ts_rs::TS), ts(export, export_to = "core.ts"))]
#[serde(rename_all = "camelCase")]
pub struct NumberView {
    pub name: String,
    pub points: Vec<(u32, f64)>,
}

/// Where the time of the latest steps went, in percent, and each step in seconds.
#[derive(Clone, Debug, PartialEq, Serialize)]
#[cfg_attr(test, derive(ts_rs::TS), ts(export, export_to = "core.ts"))]
#[serde(rename_all = "camelCase")]
pub struct TimeView {
    pub text: String,
    pub mac: u32,
    pub sending: u32,
    pub script: u32,
    pub steps: Vec<TimeStep>,
}

#[derive(Clone, Debug, PartialEq, Serialize)]
#[cfg_attr(test, derive(ts_rs::TS), ts(export, export_to = "core.ts"))]
pub struct TimeStep {
    pub step: u32,
    pub mac: f64,
    pub sending: f64,
    pub script: f64,
}

#[derive(Clone, Debug, PartialEq, Serialize)]
#[cfg_attr(test, derive(ts_rs::TS), ts(export, export_to = "core.ts"))]
#[serde(rename_all = "camelCase")]
pub struct SavedView {
    pub name: String,
    pub path: String,
    pub step: u32,
    /// Only to ask the model, not to train on from.
    pub to_ask: bool,
    /// At least. Milliseconds since 1970.
    pub kept_until: Option<f64>,
}

#[derive(Clone, Debug, PartialEq, Serialize)]
#[cfg_attr(test, derive(ts_rs::TS), ts(export, export_to = "core.ts"))]
#[serde(rename_all = "camelCase")]
pub struct CarryOnView {
    pub text: String,
    pub can: bool,
}

#[derive(Clone, Debug, PartialEq, Serialize)]
#[cfg_attr(test, derive(ts_rs::TS), ts(export, export_to = "core.ts"))]
#[serde(rename_all = "camelCase")]
pub struct JobSettings {
    pub steps: Option<u32>,
    pub batch_size: Option<u32>,
    pub learning_rate: Option<f64>,
    pub rank: Option<u32>,
}

#[derive(Clone, Debug, PartialEq, Serialize)]
#[cfg_attr(test, derive(ts_rs::TS), ts(export, export_to = "core.ts"))]
#[serde(rename_all = "camelCase")]
pub struct Failure {
    pub code: String,
    pub text: String,
}

/// A done job's data on its host.
#[derive(Clone, Debug, PartialEq, Serialize)]
#[cfg_attr(test, derive(ts_rs::TS), ts(export, export_to = "core.ts"))]
#[serde(rename_all = "camelCase")]
pub struct HeldView {
    /// Whether the host still has it, and what that means.
    pub text: String,
    /// Finish works now.
    pub reachable: bool,
    /// So does Try it. A script may have saved nothing to try.
    pub can_try: bool,
    pub finished: bool,
    pub finishing: bool,
    pub problem: Option<String>,
}

#[derive(Clone, Debug, PartialEq, Serialize)]
#[cfg_attr(test, derive(ts_rs::TS), ts(export, export_to = "core.ts"))]
#[serde(rename_all = "camelCase")]
pub struct ChatView {
    pub job_id: String,
    pub exchanges: Vec<Exchange>,
    pub running: bool,
    pub problem: Option<String>,
}

#[derive(Clone, Debug, PartialEq, Serialize)]
#[cfg_attr(test, derive(ts_rs::TS), ts(export, export_to = "core.ts"))]
#[serde(rename_all = "camelCase")]
pub struct ShareView {
    pub title: &'static str,
    pub detail: String,
    pub tone: Tone,
    pub on: bool,
    pub job: Option<FriendsJobView>,
    pub reach: Option<ReachView>,
    pub has_code: bool,
    pub endpoint_id: Option<String>,
    pub relay: Option<String>,
    pub lid_notice: bool,
    pub notice: Option<String>,
    pub settings_pending: bool,
    pub memory_cap_percent: u32,
    pub memory_cap_gb: f64,
    pub only_on_power: bool,
    pub chip: String,
    pub memory_gb: f64,
    pub on_battery: bool,
    pub battery_percent: Option<u32>,
    /// None when this copy can't: it isn't in an Applications folder.
    pub open_at_login: Option<bool>,
}

#[derive(Clone, Debug, PartialEq, Serialize)]
#[cfg_attr(test, derive(ts_rs::TS), ts(export, export_to = "core.ts"))]
#[serde(rename_all = "camelCase")]
pub struct FriendsJobView {
    pub model: String,
    pub session_id: String,
    pub started_at: f64,
    pub last_activity: f64,
    pub step: u32,
    pub loss: Option<f64>,
    pub memory_gb: f64,
    /// All that's left is for the friend to finish it.
    pub trained: bool,
}

#[derive(Clone, Debug, PartialEq, Serialize)]
#[cfg_attr(test, derive(ts_rs::TS), ts(export, export_to = "core.ts"))]
#[serde(rename_all = "camelCase")]
pub struct ReachView {
    pub text: &'static str,
    pub tone: Tone,
}

#[derive(Clone, Debug, PartialEq, Serialize)]
#[cfg_attr(test, derive(ts_rs::TS), ts(export, export_to = "core.ts"))]
#[serde(rename_all = "camelCase")]
pub struct SelfTestView {
    pub running: bool,
    pub status: String,
    pub tone: Tone,
    pub steps: u32,
    pub points: Vec<(u32, f64)>,
    /// None until a run has finished.
    pub passed: Option<bool>,
    pub checks: Vec<CheckRow>,
    pub answers: Vec<TestAnswer>,
    pub report: Option<String>,
    /// The newest saved one, also from before PostLab was opened.
    pub last: Option<LastTestView>,
}

#[derive(Clone, Debug, PartialEq, Serialize)]
#[cfg_attr(test, derive(ts_rs::TS), ts(export, export_to = "core.ts"))]
#[serde(rename_all = "camelCase")]
pub struct TestAnswer {
    pub prompt: String,
    pub base: String,
    pub finetuned: String,
    pub base_pirate: bool,
    pub finetuned_pirate: bool,
}

#[derive(Clone, Copy, Debug, PartialEq, Serialize)]
#[cfg_attr(test, derive(ts_rs::TS), ts(export, export_to = "core.ts"))]
#[serde(rename_all = "camelCase")]
pub struct LastTestView {
    pub at: f64,
    pub passed: bool,
}
