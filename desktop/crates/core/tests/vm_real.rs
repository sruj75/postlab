//! A Mac in a virtual machine comes, goes, freezes and crashes, and this one says when it saw that.
//!
//!     scripts/vm.sh new && scripts/vm.sh install && scripts/vm.sh open
//!     POSTLAB_VM_FOLDER=<folder> cargo test -p postlab-core --test vm_real -- --ignored --nocapture
//!
//! Writes an invitation to `<folder>/link`, for the PostLab there, and everything it sees with the
//! time to `<folder>/seen`, until there's a file `<folder>/stop`. Needs the internet, for iroh.

mod common;
#[macro_use]
mod two;

use std::io::Write;
use std::path::PathBuf;
use std::time::Duration;

use postlab_core::settings::Page;
use time::OffsetDateTime;
use two::*;

#[test]
#[ignore = "needs a virtual machine with PostLab, and somebody who switches things off there"]
fn what_is_seen_of_a_mac_in_a_vm() {
    let folder = PathBuf::from(std::env::var("POSTLAB_VM_FOLDER").unwrap());
    let postlab = open(false);
    postlab.app.connections().set_name("Asha").unwrap();
    postlab.app.show_page(Page::Network);
    postlab.app.set_sharing(true, true);
    within(60, "reachable", || {
        shown!(postlab, Share)
            .and_then(|share| share.reach)
            .is_some_and(|reach| reach.text == "Reachable from anywhere")
    });
    std::fs::write(folder.join("link"), postlab.app.invite().unwrap()).unwrap();
    let mut seen = std::fs::File::create(folder.join("seen")).unwrap();
    let mut before = String::new();
    while !folder.join("stop").exists() {
        let hosts = shown!(postlab, Hosts).unwrap_or_default();
        let show = |h: &postlab_core::view::HostView| {
            let how = h.path.as_ref().map(|path| if path.relay { "relay" } else { "direct" });
            format!("{} {}", h.status, how.unwrap_or("not connected"))
        };
        let now = hosts.iter().map(show).collect::<Vec<_>>().join(", ");
        if now != before {
            let at = OffsetDateTime::now_utc();
            let seconds = at.unix_timestamp_nanos() as f64 / 1e9;
            writeln!(seen, "{seconds:.1} {}", if now.is_empty() { "nobody" } else { &now }).unwrap();
            before = now;
        }
        std::thread::sleep(Duration::from_millis(20));
    }
}
