//! Base models on offer, and error codes in words a renter can act on (SPEC-app-rent).

use crate::hosts::HostInfo;

/// `need_gb` is the engine's own estimate (weights × 1.5 + 0.5, `postlab.engine.guards`), measured from
/// the Hub on 2026-12-24 and 26.
#[derive(Clone, Copy, Debug, PartialEq)]
pub struct ModelSuggestion {
    /// The 4-bit file a Mac trains. Tinker's name is the same without "-bnb-4bit".
    pub id: &'static str,
    pub name: &'static str,
    pub need_gb: f64,
    /// It passed the checks in docs/models.md.
    pub tested: bool,
}

const fn model(id: &'static str, name: &'static str, need_gb: f64, tested: bool) -> ModelSuggestion {
    ModelSuggestion { id, name, need_gb, tested }
}

/// Smallest first. Scripts have the same list (`postlab.models`, spec/fixtures/models.json).
pub const MODELS: [ModelSuggestion; 13] = [
    model("unsloth/Qwen2.5-0.5B-Instruct-bnb-4bit", "Qwen 2.5 · 0.5B", 1.14, true),
    model("unsloth/Qwen3-0.6B-bnb-4bit", "Qwen 3 · 0.6B", 1.3, true),
    model("unsloth/Llama-3.2-1B-Instruct-bnb-4bit", "Llama 3.2 · 1B", 1.9, true),
    model("unsloth/Qwen2.5-1.5B-Instruct-bnb-4bit", "Qwen 2.5 · 1.5B", 2.1, true),
    model("unsloth/Qwen3-1.7B-bnb-4bit", "Qwen 3 · 1.7B", 2.4, true),
    model("unsloth/Llama-3.2-3B-Instruct-bnb-4bit", "Llama 3.2 · 3B", 3.6, false),
    model("unsloth/Qwen3-4B-bnb-4bit", "Qwen 3 · 4B", 4.2, false),
    model("unsloth/Qwen3-4B-Instruct-2507-bnb-4bit", "Qwen 3 · 4B Instruct", 4.2, false),
    model("unsloth/Qwen2.5-7B-Instruct-bnb-4bit", "Qwen 2.5 · 7B", 8.25, false),
    model("unsloth/Llama-3.1-8B-Instruct-bnb-4bit", "Llama 3.1 · 8B", 8.5, false),
    model("unsloth/Qwen3-8B-bnb-4bit", "Qwen 3 · 8B", 9.0, false),
    model("unsloth/Qwen3-14B-bnb-4bit", "Qwen 3 · 14B", 14.4, false),
    model("unsloth/Qwen3-32B-bnb-4bit", "Qwen 3 · 32B", 27.3, false),
];

impl ModelSuggestion {
    pub fn approx_gb(&self) -> u32 {
        self.need_gb.ceil() as u32
    }

    /// The file's size, of which `need_gb` is worked out.
    pub fn weights_gb(&self) -> f64 {
        (self.need_gb - 0.5) / 1.5
    }

    pub fn licence(&self) -> &'static str {
        if self.id.contains("Llama") { "Llama Community License" } else { "Apache 2.0" }
    }

    /// The engine refuses a model whose estimate is above the host's limit.
    pub fn fits(&self, host: &HostInfo) -> bool {
        self.need_gb <= host.max_model_gb
    }
}

/// A model on offer by its name here, any other by its own without the account. `id` may be
/// Tinker's name, from a script.
pub fn model_name(id: &str) -> &str {
    fn plain(id: &str) -> &str {
        let name = id.rsplit('/').next().unwrap_or(id);
        name.strip_suffix("-bnb-4bit").unwrap_or(name)
    }
    let known = MODELS.iter().find(|model| plain(model.id) == plain(id)).map(|model| model.name);
    known.unwrap_or_else(|| id.rsplit('/').next().unwrap_or(id))
}

/// The app's own error code: each Mac that could have had the job refused it. The message says why.
pub const NO_MAC: &str = "no_mac";

/// Every `error` code in plain words. The code itself is shown in small text next to it.
pub fn error_text(code: &str, detail: &str) -> String {
    if code == NO_MAC {
        return detail.into();
    }
    let plain = match code {
        "insufficient_memory" => "The host doesn't have enough memory for this model. Try a smaller one.",
        "on_battery" => "The host Mac was unplugged.",
        "not_available" => "That Mac isn't available right now.",
        "low_battery" => "The host Mac's battery got low.",
        "stopped_by_host" => "The host's owner stopped this job.",
        "busy" => "The host is busy with another job. Try again when it's free.",
        "unauthorized" => "The Mac didn't let you in: you may not be connected with its owner any more.",
        "unavailable" => "Can't reach the host. Check that it's awake, online and sharing.",
        "session_not_found" => "The host no longer has this job (it may have restarted). Start it again.",
        "checkpoint_not_found" => "The host no longer has that checkpoint. Start the job again.",
        "nothing_to_resume" => "There's no checkpoint to continue from. Start the job again.",
        "disk_full" => "This Mac's disk is full. Free some space, then try again.",
        "gpu_failed" => {
            "The Mac's graphics chip gave up, most likely because its memory was full. Close other apps there and try again."
        }
        "cut_off" => "Its process on this Mac ended before the run was through.",
        "not_finite" => "The training's numbers got too large to compute with. Try a lower learning rate.",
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
        "recipe_failed" => "The recipe stopped with an error",
        "invalid_eval_prompts" => "There's a problem with the eval prompts file",
        _ => "Something went wrong",
    };
    let detail = detail.trim().trim_end_matches('.');
    format!("{what}: {}.", if detail.is_empty() { "no details" } else { detail })
}
