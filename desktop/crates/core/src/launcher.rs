//! The command that runs a `postlab` Python module (SPEC-app-shell).

use std::collections::BTreeMap;
use std::path::{Path, PathBuf};

use crate::platform;
use crate::process::Command;

#[derive(Clone, Debug, PartialEq, Eq)]
pub enum Mode {
    /// `uv run --project <repo>/python …`, so Python edits apply without rebuilding the app.
    /// Switched on by `POSTLAB_DEV_PYTHON_PROJECT`.
    Dev { project: PathBuf, uv: PathBuf },
    /// The interpreter of the environment the app set up on first launch.
    Runtime { python: PathBuf },
}

pub type Env = BTreeMap<String, String>;

impl Mode {
    pub fn from_env(env: &Env, bundled_uv: Option<&Path>) -> Option<Self> {
        let project = env.get("POSTLAB_DEV_PYTHON_PROJECT").filter(|p| !p.is_empty())?;
        let uv = bundled_uv.map_or_else(|| find_uv(env), Path::to_path_buf);
        Some(Self::Dev { project: project.into(), uv })
    }
}

fn find_uv(env: &Env) -> PathBuf {
    let home = env.get("HOME").cloned().unwrap_or_default();
    let path = env.get("PATH").cloned().unwrap_or_default();
    std::env::split_paths(&path)
        .chain(["/opt/homebrew/bin".into(), "/usr/local/bin".into()])
        .chain([".local/bin", ".cargo/bin"].map(|dir| Path::new(&home).join(dir)))
        .map(|dir| dir.join("uv"))
        .find(|uv| platform::is_executable(uv))
        .unwrap_or_else(|| "/usr/local/bin/uv".into()) // launching it fails with a clear error
}

#[derive(Clone, Debug)]
pub struct PythonLauncher {
    pub mode: Mode,
    pub parent_pid: u32,
    pub base_env: Env,
}

impl PythonLauncher {
    pub fn command(&self, module: &str, args: &[String], stderr_log: Option<PathBuf>) -> Command {
        // Only these variables reach Python, and PATH is fixed. Nothing else leaks from the app.
        // The last is for tests on Macs that never get a direct way to each other.
        let mut env: Env = ["HOME", "HF_HOME", "POSTLAB_THROUGH_RELAY"]
            .into_iter()
            .filter_map(|name| Some((name.to_string(), self.base_env.get(name)?.clone())))
            .collect();
        env.insert("PATH".into(), "/usr/bin:/bin".into());
        // transformers' advice is noise in a log a person may read.
        env.insert("TRANSFORMERS_NO_ADVISORY_WARNINGS".into(), "1".into());

        let mut all: Vec<String> = Vec::new();
        let program = match &self.mode {
            Mode::Dev { project, uv } => {
                all.extend(["run", "--project"].map(String::from));
                all.push(project.to_string_lossy().into_owned());
                all.extend(["--extra", "engine", "--frozen", "python"].map(String::from));
                uv.clone()
            }
            Mode::Runtime { python } => python.clone(),
        };
        all.extend(["-I", "-m", module].map(String::from));
        all.extend_from_slice(args);
        all.extend(["--parent-pid".into(), self.parent_pid.to_string()]);
        Command { program, args: all, env, stderr_log, ..Command::default() }
    }
}
