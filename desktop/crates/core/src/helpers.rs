//! What every model needs to run a Python helper.

use std::path::PathBuf;
use std::sync::Arc;

use crate::process::{Command, ProcessFailure, ProcessRunner};

/// The command for a `postlab` module and its arguments.
pub type MakeCommand = Arc<dyn Fn(&str, Vec<String>) -> Command + Send + Sync>;

/// Called after a model has changed, never with one of its locks held.
pub type Changed = Arc<dyn Fn() + Send + Sync>;

#[derive(Clone)]
pub struct Helpers {
    pub runner: ProcessRunner,
    pub command: MakeCommand,
    /// Where key files go.
    pub run_dir: PathBuf,
}

impl ProcessFailure {
    /// The last thing the child said, which names the problem: a traceback's opening lines mean
    /// nothing to anyone.
    pub fn reason(&self) -> String {
        match self {
            Self::LaunchFailed(why) => why.clone(),
            Self::Exited { code, stderr_tail } => stderr_tail
                .lines()
                .rfind(|line| !line.trim().is_empty())
                .map_or_else(|| format!("exit code {code}"), |line| line.trim().to_string()),
        }
    }
}

/// `["--host", "x"]` from anything printable.
#[macro_export]
macro_rules! args {
    ($($arg:expr),* $(,)?) => { vec![$($arg.to_string()),*] };
}
