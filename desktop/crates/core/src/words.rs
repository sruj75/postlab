//! Base models on offer, and error codes in words a renter can act on (SPEC-app-rent).

use crate::hosts::HostInfo;

/// `need_gb` is the engine's own estimate (weights × 1.5, `postlab.engine.guards`), measured from
/// the Hub on 2026-12-21.
#[derive(Clone, Copy, Debug, PartialEq)]
pub struct ModelSuggestion {
    pub id: &'static str,
    pub name: &'static str,
    pub need_gb: f64,
}

pub const MODELS: [ModelSuggestion; 3] = [
    ModelSuggestion { id: "mlx-community/Qwen2.5-0.5B-Instruct-4bit", name: "Qwen 2.5 · 0.5B", need_gb: 0.39 },
    ModelSuggestion { id: "mlx-community/Qwen2.5-1.5B-Instruct-4bit", name: "Qwen 2.5 · 1.5B", need_gb: 1.21 },
    ModelSuggestion { id: "mlx-community/Qwen2.5-7B-Instruct-4bit", name: "Qwen 2.5 · 7B", need_gb: 5.99 },
];

impl ModelSuggestion {
    pub fn approx_gb(&self) -> u32 {
        self.need_gb.ceil() as u32
    }

    /// The engine refuses a model whose estimate is above the host's limit.
    pub fn fits(&self, host: &HostInfo) -> bool {
        self.need_gb <= host.max_model_gb
    }
}

/// A model on offer by its name here, any other by its own without the account.
pub fn model_name(id: &str) -> &str {
    let known = MODELS.iter().find(|model| model.id == id).map(|model| model.name);
    known.unwrap_or_else(|| id.rsplit('/').next().unwrap_or(id))
}

/// Every `error` code in plain words. The code itself is shown in small text next to it.
pub fn error_text(code: &str, detail: &str) -> String {
    let plain = match code {
        "insufficient_memory" => "The host doesn't have enough memory for this model. Try a smaller one.",
        "on_battery" => "The host Mac was unplugged.",
        "low_battery" => "The host Mac's battery got low.",
        "stopped_by_host" => "The host's owner stopped this job.",
        "busy" => "The host is busy with another job. Try again when it's free.",
        "unauthorized" => "The host didn't accept the key. Ask for a new pairing code.",
        "unavailable" => "Can't reach the host. Check that it's awake, online and sharing.",
        "session_not_found" => "The host no longer has this job (it may have restarted). Start it again.",
        "checkpoint_not_found" => "The host no longer has that checkpoint. Start the job again.",
        "nothing_to_resume" => "There's no checkpoint to continue from. Start the job again.",
        "too_large" => "A request was too big for the host. Try shorter examples.",
        "http_error" => "The host gave an unexpected answer. Check both Macs run the same PostLab version.",
        _ => "",
    };
    if !plain.is_empty() {
        return plain.into();
    }
    let what = match code {
        "invalid_request" => "The host refused a request",
        "invalid_dataset" => "There's a problem with the dataset",
        "invalid_eval_prompts" => "There's a problem with the eval prompts file",
        _ => "Something went wrong",
    };
    let detail = detail.trim().trim_end_matches('.');
    format!("{what}: {}.", if detail.is_empty() { "no details" } else { detail })
}
