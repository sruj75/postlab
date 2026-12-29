mod common;

use std::fs;
use std::os::unix::fs::PermissionsExt;
use std::path::Path;
use std::time::Duration;

use common::*;
use postlab_core::keyfile;
use postlab_core::process::{Command, ProcessRunner};
use postlab_core::secrets::{Keychain, MemorySecrets, SecretError, Secrets, load_or_create};

fn mode(path: &Path) -> u32 {
    fs::metadata(path).unwrap().permissions().mode() & 0o777
}

#[test]
fn key_files_are_private() {
    let dir = TempDir::new();
    let run = dir.join("a/run");
    let key = keyfile::write("k-1234567890abcdef", &run).unwrap();
    assert_eq!((mode(&key), mode(&run)), (0o600, 0o700));
    assert_eq!(fs::read_to_string(&key).unwrap(), "k-1234567890abcdef");
    // A folder that was already there and open to others is closed too.
    fs::set_permissions(&run, fs::Permissions::from_mode(0o755)).unwrap();
    keyfile::write("k-1234567890abcdef", &run).unwrap();
    assert_eq!(mode(&run), 0o700);
}

#[test]
fn a_key_file_goes_however_its_child_ends() {
    let (runner, dir) = (ProcessRunner::default(), TempDir::new());
    let with_key = |command: Command| {
        let key = keyfile::write(&keyfile::generate(), &dir.0).unwrap();
        (key.clone(), Command { delete_after_exit: vec![key], ..command })
    };

    // It exits normally, having seen the file.
    let key = keyfile::write("k", &dir.0).unwrap();
    let script = sh(&format!("stat -f %Lp '{}'", key.display()));
    let child = runner.start(Command { delete_after_exit: vec![key.clone()], ..script }).unwrap();
    assert_eq!(child.collect::<Vec<_>>(), ["600"]);
    assert!(!key.exists());

    let (key, command) = with_key(emit(2, &[]));
    runner.start(command).unwrap().finish().unwrap_err();
    assert!(!key.exists(), "after a failure");

    let (key, command) = with_key(emit(0, &[("STEP_DELAY", "5")]));
    let child = runner.start(command).unwrap();
    assert!(key.exists());
    drop(child);
    wait_until("the stopped child's key is gone", || !key.exists());

    let (key, command) = with_key(Command { program: "/nonexistent/python".into(), ..Command::default() });
    assert!(runner.start(command).is_err());
    assert!(!key.exists(), "after a failed launch");

    runner.stop_all(Duration::from_secs(1));
    let (key, command) = with_key(sh("true"));
    assert!(runner.start(command).is_err());
    assert!(!key.exists(), "after quitting");
}

#[test]
fn the_sweep_removes_leftover_key_files_only() {
    let dir = TempDir::new();
    let key = keyfile::write("k", &dir.0).unwrap();
    let other = dir.join("selftest-job");
    fs::create_dir(&other).unwrap();
    keyfile::sweep(&dir.0);
    assert!(!key.exists() && other.exists());
    keyfile::sweep(&dir.join("missing"));
}

#[test]
fn generated_keys_are_long_and_unique() {
    let (a, b) = (keyfile::generate(), keyfile::generate());
    assert_ne!(a, b);
    assert_eq!(a.len(), 43);
    assert!(a.chars().all(|c| c.is_ascii_alphanumeric() || c == '-' || c == '_'));
}

#[test]
fn uuids_are_upper_case() {
    let id = keyfile::uuid();
    assert_eq!(id.split('-').map(str::len).collect::<Vec<_>>(), [8, 4, 4, 4, 12]);
    assert!(id.chars().all(|c| c == '-' || c.is_ascii_digit() || ('A'..='F').contains(&c)));
    assert_eq!(&id[14..15], "4");
}

fn stores_replaces_and_deletes(secrets: &dyn Secrets) {
    assert_eq!(secrets.get("host-key").unwrap(), None);
    secrets.set("host-key", "first-secret-value").unwrap();
    assert_eq!(secrets.get("host-key").unwrap().as_deref(), Some("first-secret-value"));
    secrets.set("host-key", "second-secret-value").unwrap();
    assert_eq!(secrets.get("host-key").unwrap().as_deref(), Some("second-secret-value"));
    assert_eq!(secrets.get("renter-key").unwrap(), None);
    secrets.delete("host-key").unwrap();
    assert_eq!(secrets.get("host-key").unwrap(), None);
    secrets.delete("host-key").unwrap(); // deleting a missing item is fine
}

#[test]
fn the_keychain_stores_replaces_and_deletes_a_secret() {
    let service = format!("com.srujan.postlab.tests.{}", keyfile::uuid());
    stores_replaces_and_deletes(&Keychain::new(&service));
    stores_replaces_and_deletes(&MemorySecrets::default());
}

#[test]
fn keychain_services_are_separate() {
    let [a, b] = [(); 2].map(|()| Keychain::new(format!("com.srujan.postlab.tests.{}", keyfile::uuid())));
    a.set("k", "only-in-a-123456").unwrap();
    let seen = b.get("k");
    a.delete("k").unwrap();
    assert_eq!(seen.unwrap(), None);
}

/// Answers as slowly as the Keychain can.
#[derive(Default)]
struct Slow(MemorySecrets);

impl Secrets for Slow {
    fn get(&self, account: &str) -> Result<Option<String>, SecretError> {
        let found = self.0.get(account);
        std::thread::sleep(std::time::Duration::from_millis(50));
        found
    }
    fn set(&self, account: &str, secret: &str) -> Result<(), SecretError> {
        self.0.set(account, secret)
    }
    fn delete(&self, account: &str) -> Result<(), SecretError> {
        self.0.delete(account)
    }
}

#[test]
fn two_that_need_a_new_secret_at_once_get_the_same_one() {
    let keys = Slow::default();
    let made: Vec<String> = std::thread::scope(|scope| {
        let threads: Vec<_> = (0..3).map(|_| scope.spawn(|| load_or_create(&keys, "link-identity").unwrap())).collect();
        threads.into_iter().map(|thread| thread.join().unwrap()).collect()
    });
    assert!(made.iter().all(|secret| *secret == made[0]));
}
