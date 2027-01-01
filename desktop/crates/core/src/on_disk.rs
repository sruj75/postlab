//! Which of the models on offer are on this Mac already, so that a run can begin at once (SPEC-network:
//! What a laptop offers).

use std::collections::BTreeMap;
use std::env;
use std::fs;
use std::path::{Path, PathBuf};

use crate::words::MODELS;

/// Where the engine's downloads go.
pub fn hugging_face(home: &Path) -> PathBuf {
    env::var_os("HF_HOME").map_or_else(|| home.join(".cache/huggingface"), PathBuf::from)
}

/// How many GB of each. The rest, and models that aren't on offer, are nobody's business.
pub fn models(hugging_face: &Path) -> BTreeMap<String, f64> {
    let gb = |bytes: u64| bytes as f64 / f64::from(1 << 30);
    let found = MODELS.iter().filter_map(|model| {
        let name = model.id.replace('/', "--");
        let repo = hugging_face.join(format!("hub/models--{name}"));
        if is_whole(&repo) {
            return Some((model.id.to_owned(), (model.weights_gb() * 10.0).round() / 10.0));
        }
        let whole = size(&repo.join("blobs"), 0);
        // Some layers of it, for a run that several Macs share.
        let parts = size(&hugging_face.join("postlab-parts").join(&name), 2);
        let there = (gb(whole.max(parts)) * 10.0).round() / 10.0;
        (there > 0.0).then(|| (model.id.to_owned(), there))
    });
    found.collect()
}

/// Whether nothing is left to fetch: all of its weights are there. How big they are is only known roughly.
fn is_whole(repo: &Path) -> bool {
    let names = |folder: &Path| -> Vec<String> {
        // A link to what isn't there doesn't count.
        let files = fs::read_dir(folder).into_iter().flatten().flatten().filter(|file| file.path().exists());
        files.map(|file| file.file_name().to_string_lossy().into_owned()).collect()
    };
    let fetching = names(&repo.join("blobs")).iter().any(|name| name.ends_with(".incomplete"));
    let versions = names(&repo.join("snapshots"));
    !fetching
        && versions.iter().any(|version| {
            let files = names(&repo.join("snapshots").join(version));
            let weights: Vec<_> = files.iter().filter_map(|name| name.strip_suffix(".safetensors")).collect();
            // "model", or "model-00001-of-00002" and so on.
            let parts = weights.iter().find_map(|name| name.rsplit_once("-of-")?.1.parse::<usize>().ok());
            files.iter().any(|name| name == "config.json") && weights.len() >= parts.unwrap_or(1)
        })
}

/// Of the files in it. A download that isn't whole yet doesn't count.
fn size(folder: &Path, deeper: u32) -> u64 {
    let Ok(files) = fs::read_dir(folder) else { return 0 };
    let one = |file: fs::DirEntry| {
        let name = file.file_name().to_string_lossy().into_owned();
        let Ok(about) = file.metadata() else { return 0 };
        if about.is_dir() {
            return if deeper > 0 { size(&file.path(), deeper - 1) } else { 0 };
        }
        if name.ends_with(".incomplete") || name.ends_with(".coming") { 0 } else { about.len() }
    };
    files.flatten().map(one).sum()
}
