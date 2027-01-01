//! Child processes, their output line by line, and stopping them (SPEC-app-shell: ProcessRunner).

use std::collections::{BTreeMap, HashMap, VecDeque};
use std::fs::{self, File, OpenOptions};
use std::io::{BufRead, BufReader, Read, Write};
use std::path::{Path, PathBuf};
use std::process::{Child, ChildStdin, Stdio};
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::mpsc::{self, Receiver, Sender};
use std::sync::{Arc, Mutex};
use std::thread;
use std::time::{Duration, Instant};

use crate::platform;
use crate::sync::LockExt;

/// A child process to run: absolute program path, arguments and the complete environment.
#[derive(Clone, Debug, Default, PartialEq, Eq)]
pub struct Command {
    pub program: PathBuf,
    pub args: Vec<String>,
    pub env: BTreeMap<String, String>,
    /// Receives the child's stderr, added at the end.
    pub stderr_log: Option<PathBuf>,
    /// stderr joins the lines from stdout instead (runtime setup shows both).
    pub merge_stderr: bool,
    /// Gives the child a stdin to read requests from; otherwise it reads end of file.
    pub with_input: bool,
    /// Files removed once the child has exited, however it ended (key files).
    pub delete_after_exit: Vec<PathBuf>,
}

#[derive(Clone, Debug, PartialEq, Eq)]
pub enum ProcessFailure {
    LaunchFailed(String),
    /// `code` is negative when a signal ended the child.
    Exited {
        code: i32,
        stderr_tail: String,
    },
}

/// A child's stdin, for helpers that read requests line by line (Try it's chat, the link).
#[derive(Clone, Default)]
pub struct ProcessInput(Arc<Mutex<Option<ChildStdin>>>);

impl ProcessInput {
    /// Writes `line` and a newline. False once closed or when the child has gone.
    pub fn send(&self, line: &str) -> bool {
        let mut pipe = self.0.locked();
        let Some(stdin) = pipe.as_mut() else { return false };
        stdin.write_all(format!("{line}\n").as_bytes()).and_then(|()| stdin.flush()).is_ok()
    }

    /// End of input: a well-behaved helper exits when it reads that.
    pub fn close(&self) {
        *self.0.locked() = None;
    }
}

/// A started child: its output, then how it ended. Dropping it stops the child.
pub struct Running {
    pub pid: u32,
    pub input: ProcessInput,
    events: Receiver<Event>,
    ended: Option<Result<(), ProcessFailure>>,
    stop: Box<dyn Fn() + Send>,
}

enum Event {
    Line(String),
    End(Result<(), ProcessFailure>),
}

impl Iterator for Running {
    type Item = String;

    /// Blocks until the child prints a line. None once it has exited.
    fn next(&mut self) -> Option<String> {
        if self.ended.is_some() {
            return None;
        }
        match self.events.recv() {
            Ok(Event::Line(line)) => Some(line),
            Ok(Event::End(result)) => {
                self.ended = Some(result);
                None
            }
            Err(_) => {
                self.ended = Some(Ok(()));
                None
            }
        }
    }
}

impl Running {
    /// Waits for the child to exit. An exit we asked for is never an error.
    pub fn finish(mut self) -> Result<(), ProcessFailure> {
        while self.next().is_some() {}
        self.ended.take().unwrap_or(Ok(()))
    }
}

impl Drop for Running {
    fn drop(&mut self) {
        if self.ended.is_none() {
            (self.stop)();
        }
    }
}

/// Runs children. Clones share the same children.
#[derive(Clone)]
pub struct ProcessRunner(Arc<Inner>);

struct Inner {
    grace: Duration,
    children: Mutex<HashMap<u32, Arc<Tracked>>>,
    /// Set at quit, so a helper that restarts itself can't outlive the app.
    closed: AtomicBool,
    /// One launch at a time: a pipe is made, then marked close-on-exec, and a child launched in
    /// between would inherit it and hold it open.
    launching: Mutex<()>,
}

struct Tracked {
    /// Signals are sent with this lock held and only while the child isn't reaped, so its pid
    /// can't already belong to another process.
    child: Mutex<Child>,
    stop_requested: AtomicBool,
    cleanup: Vec<PathBuf>,
    events: Sender<Event>,
}

impl Tracked {
    fn is_running(&self) -> bool {
        matches!(self.child.locked().try_wait(), Ok(None))
    }

    fn terminate(&self) {
        let mut child = self.child.locked();
        if matches!(child.try_wait(), Ok(None)) {
            platform::terminate(&mut child);
        }
    }

    fn kill(&self) {
        let _ = self.child.locked().kill(); // does nothing once the child is reaped
    }

    fn clean_up(&self) {
        for file in &self.cleanup {
            let _ = fs::remove_file(file);
        }
    }
}

impl Default for ProcessRunner {
    fn default() -> Self {
        Self::new(Duration::from_secs(5))
    }
}

impl ProcessRunner {
    /// `grace` is how long a child has between SIGTERM and SIGKILL.
    pub fn new(grace: Duration) -> Self {
        Self(Arc::new(Inner {
            grace,
            children: Mutex::default(),
            closed: AtomicBool::new(false),
            launching: Mutex::default(),
        }))
    }

    pub fn pids(&self) -> Vec<u32> {
        self.0.children.locked().keys().copied().collect()
    }

    /// Quitting: everything was told to stop, and nothing can start.
    pub fn is_closed(&self) -> bool {
        self.0.closed.load(Ordering::SeqCst)
    }

    pub fn start(&self, command: Command) -> Result<Running, ProcessFailure> {
        let launched = self.launch(&command);
        launched.inspect_err(|_| {
            for file in &command.delete_after_exit {
                let _ = fs::remove_file(file);
            }
        })
    }

    fn launch(&self, command: &Command) -> Result<Running, ProcessFailure> {
        let failed = |e: std::io::Error| ProcessFailure::LaunchFailed(e.to_string());
        let (output, mut child) = {
            let _one_at_a_time = self.0.launching.locked();
            if self.0.closed.load(Ordering::SeqCst) {
                return Err(ProcessFailure::LaunchFailed("PostLab is quitting".into()));
            }
            let (output, stdout) = std::io::pipe().map_err(failed)?;
            let mut spawn = std::process::Command::new(&command.program);
            spawn.args(&command.args).env_clear().envs(&command.env);
            spawn.stdin(if command.with_input { Stdio::piped() } else { Stdio::null() });
            if command.merge_stderr {
                spawn.stderr(stdout.try_clone().map_err(failed)?);
            } else {
                spawn.stderr(Stdio::piped());
            }
            spawn.stdout(stdout);
            (output, spawn.spawn().map_err(failed)?)
            // `spawn` holds our copies of the pipe's write end; dropping it here lets us see EOF.
        };

        let pid = child.id();
        let input = ProcessInput(Arc::new(Mutex::new(child.stdin.take())));
        let errors = child.stderr.take().map(|pipe| ErrorTail::read(pipe, command.stderr_log.as_deref()));
        let (events, receiver) = mpsc::channel();
        let tracked = Arc::new(Tracked {
            child: Mutex::new(child),
            stop_requested: AtomicBool::new(false),
            cleanup: command.delete_after_exit.clone(),
            events,
        });
        self.0.children.locked().insert(pid, tracked.clone());

        let (runner, their_input) = (self.clone(), input.clone());
        let theirs = tracked.clone();
        thread::Builder::new()
            .name(format!("child-{pid}"))
            .spawn(move || runner.follow(&theirs, output, &their_input, errors))
            .map_err(|e| {
                tracked.kill();
                failed(e)
            })?;

        let runner = self.clone();
        Ok(Running {
            pid,
            input,
            events: receiver,
            ended: None,
            stop: Box::new(move || runner.stop_child(&tracked, None)),
        })
    }

    /// Reads a child's output to the end, waits for it, and tidies up.
    fn follow(&self, child: &Arc<Tracked>, output: impl Read, input: &ProcessInput, errors: Option<ErrorTail>) {
        let mut output = BufReader::new(output);
        let mut line = Vec::new();
        while output.read_until(b'\n', &mut line).is_ok_and(|n| n > 0) {
            if line.last() == Some(&b'\n') {
                line.pop();
            }
            if !line.is_empty() {
                let _ = child.events.send(Event::Line(String::from_utf8_lossy(&line).into_owned()));
            }
            line.clear();
        }
        // Polled, not a blocking wait, so that stop() can take the lock and send its signal.
        let mut pause = Duration::from_millis(1);
        let status = loop {
            match child.child.locked().try_wait() {
                Ok(Some(status)) => break Some(status),
                Err(_) => break None,
                Ok(None) => {}
            }
            thread::sleep(pause);
            pause = (pause * 2).min(Duration::from_millis(50));
        };
        input.close();
        child.clean_up();
        let tail = errors.map(|e| e.text(Duration::from_secs(2))).unwrap_or_default();
        self.forget(child);
        let ok = status.is_some_and(|s| s.success()) || child.stop_requested.load(Ordering::SeqCst);
        let _ = child.events.send(Event::End(if ok {
            Ok(())
        } else {
            Err(ProcessFailure::Exited { code: status.map_or(-1, platform::exit_code), stderr_tail: tail })
        }));
    }

    /// SIGTERM one child, and SIGKILL after `grace` (default: the runner's). What it prints while
    /// shutting down still arrives, then it ends normally.
    pub fn stop(&self, pid: u32, grace: Option<Duration>) {
        let child = self.0.children.locked().get(&pid).cloned();
        if let Some(child) = child {
            self.stop_child(&child, grace);
        }
    }

    fn stop_child(&self, child: &Arc<Tracked>, grace: Option<Duration>) {
        child.stop_requested.store(true, Ordering::SeqCst);
        if !child.is_running() {
            return;
        }
        child.terminate();
        let (runner, child, grace) = (self.clone(), child.clone(), grace.unwrap_or(self.0.grace));
        thread::spawn(move || {
            let exits_within = |time: Duration| {
                let deadline = Instant::now() + time;
                while child.is_running() && Instant::now() < deadline {
                    thread::sleep(Duration::from_millis(20));
                }
                !child.is_running()
            };
            if !exits_within(grace) {
                child.kill();
                exits_within(Duration::from_secs(1));
            }
            // follow() normally ends things now. But if something the child had started still
            // holds its output open, whoever waits shouldn't have to wait for that too.
            thread::sleep(Duration::from_millis(500));
            child.clean_up();
            runner.forget(&child);
            let _ = child.events.send(Event::End(Ok(())));
        });
    }

    /// Not simply by pid: by now the system may have given it to a newer child.
    fn forget(&self, child: &Arc<Tracked>) {
        self.0.children.locked().retain(|_, c| !Arc::ptr_eq(c, child));
    }

    /// For quitting: SIGTERM everything, wait up to `timeout`, SIGKILL what is left, and delete
    /// their key files. Nothing can be started afterwards. Blocks, because after the app exits no
    /// thread of ours would run.
    pub fn stop_all(&self, timeout: Duration) {
        {
            let _launch_done = self.0.launching.locked();
            self.0.closed.store(true, Ordering::SeqCst);
        }
        let children: Vec<_> = self.0.children.locked().values().cloned().collect();
        for child in &children {
            child.stop_requested.store(true, Ordering::SeqCst);
            child.terminate();
        }
        let all_exit_within = |time: Duration| {
            let deadline = Instant::now() + time;
            while children.iter().any(|c| c.is_running()) && Instant::now() < deadline {
                thread::sleep(Duration::from_millis(20));
            }
        };
        all_exit_within(timeout);
        for child in &children {
            child.kill();
            child.clean_up();
        }
        all_exit_within(Duration::from_millis(200));
    }
}

/// Copies stderr to a log as it arrives and keeps the last 4 KB for error messages.
struct ErrorTail {
    text: Arc<Mutex<VecDeque<u8>>>,
    done: Receiver<()>,
}

impl ErrorTail {
    const LIMIT: usize = 4096;

    fn read(mut pipe: impl Read + Send + 'static, log: Option<&Path>) -> Self {
        let mut log = log.and_then(open_log);
        let text = Arc::new(Mutex::new(VecDeque::new()));
        let (finished, done) = mpsc::channel();
        let theirs = text.clone();
        thread::spawn(move || {
            let mut chunk = [0; 8192];
            while let Ok(n @ 1..) = pipe.read(&mut chunk) {
                if let Some(log) = &mut log {
                    let _ = log.write_all(&chunk[..n]);
                }
                let mut text = theirs.locked();
                text.extend(&chunk[..n]);
                let extra = text.len().saturating_sub(Self::LIMIT);
                text.drain(..extra);
            }
            let _ = finished.send(());
        });
        Self { text, done }
    }

    /// Waits for the last of it, but not for a grandchild that still holds the pipe.
    fn text(self, wait: Duration) -> String {
        let _ = self.done.recv_timeout(wait);
        String::from_utf8_lossy(self.text.locked().make_contiguous()).into_owned()
    }
}

fn open_log(path: &Path) -> Option<File> {
    fs::create_dir_all(path.parent()?).ok()?;
    OpenOptions::new().create(true).append(true).open(path).ok()
}
