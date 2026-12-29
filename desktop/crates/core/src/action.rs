//! Everything the page can ask for. A new action works only once it's handled here, and the page
//! gets its exact type (`ui/src/core.ts`).

use serde::Deserialize;

use crate::app::{App, DraftChange};
use crate::settings::Page;

// Not Debug: OpenLink carries what's in somebody's link.
#[derive(Clone, Deserialize)]
#[cfg_attr(test, derive(ts_rs::TS), ts(export, export_to = "core.ts"))]
#[serde(tag = "do", rename_all = "camelCase", rename_all_fields = "camelCase", deny_unknown_fields)]
pub enum Action {
    /// The first page is done; `share` is its switch.
    Begin {
        page: Page,
        share: bool,
    },
    ShowPage {
        page: Page,
    },
    SetAdvanced {
        on: bool,
    },
    RetrySetup,
    /// The question from the menu bar was answered with no.
    StopAsking,

    /// What others see.
    SetName {
        name: String,
    },
    /// The old link stops working.
    NewLink,
    /// Somebody's link, as pasted. Asks whether to connect with them.
    OpenLink {
        text: String,
    },
    /// The answer to that is yes.
    AskToConnect,
    /// Or no.
    CloseLink,
    Accept {
        person: String,
    },
    Decline {
        person: String,
    },
    /// Takes back what was asked.
    StopWaiting {
        person: String,
    },
    Disconnect {
        person: String,
    },
    /// Makes a link that adds one more Mac to mine.
    AddMac,
    /// No link any more, and no to a Mac that opened it.
    StopAdding,
    /// The number is the same on both, so it's mine.
    ConfirmMac {
        person: String,
    },
    RemoveMac {
        person: String,
    },
    /// This Mac is on its own again, or doesn't ask any more to be somebody's.
    LeaveMain,

    ChangeDraft {
        change: DraftChange,
    },
    UseSample,
    Train,

    /// Null shows the list.
    OpenJob {
        id: Option<String>,
    },
    CancelJob,
    /// Goes on with a recipe's run that was cut off or stopped.
    ContinueJob {
        id: String,
    },
    DeleteJob {
        id: String,
    },
    /// Deletes the job's data on its host.
    FinishJob {
        id: String,
    },
    OpenChat {
        id: String,
    },
    AskBoth {
        text: String,
    },
    CloseChat,

    /// Turning it off during a friend's job asks first, unless `sure`.
    SetSharing {
        on: bool,
        sure: bool,
    },
    StopFriendsJob,
    /// For the user's own scripts. The old one stops working.
    NewScriptKey,
    DismissLidNotice,
    SetLimits {
        memory_cap_percent: u32,
        only_on_power: bool,
    },

    SetOpenAtLogin {
        on: bool,
    },

    StartSelfTest {
        steps: u32,
    },
    CancelSelfTest,
}

impl App {
    /// The error is in words, for where the action was asked from. What takes longer shows its
    /// problems in the view instead.
    pub fn act(&self, action: Action) -> Result<(), String> {
        match action {
            Action::Begin { page, share } => self.begin(page, share),
            Action::ShowPage { page } => self.show_page(page),
            Action::SetAdvanced { on } => self.set_advanced(on),
            Action::RetrySetup => self.start_setup(),
            Action::StopAsking => self.stop_asking(),

            Action::SetName { name } => return self.set_name(&name),
            Action::NewLink => return self.new_link(),
            Action::OpenLink { text } => return self.open_link(&text),
            Action::AskToConnect => return self.ask_to_connect(),
            Action::CloseLink => self.close_link(),
            Action::Accept { person } => return self.accept(&person),
            Action::Decline { person } => return self.decline(&person),
            Action::StopWaiting { person } => return self.stop_waiting(&person),
            Action::Disconnect { person } => return self.disconnect(&person),
            Action::AddMac => return self.add_mac(),
            Action::StopAdding => return self.stop_adding(),
            Action::ConfirmMac { person } => return self.confirm_mac(&person),
            Action::RemoveMac { person } => return self.remove_mac(&person),
            Action::LeaveMain => return self.leave_main(),

            Action::ChangeDraft { change } => self.change_draft(change),
            Action::UseSample => self.use_sample(),
            Action::Train => self.train(),

            Action::OpenJob { id } => self.open_job(id),
            Action::CancelJob => self.cancel_job(),
            Action::ContinueJob { id } => return self.continue_job(&id),
            Action::DeleteJob { id } => return self.delete_job(&id),
            Action::FinishJob { id } => self.finish_job(&id),
            Action::OpenChat { id } => return self.open_chat(&id),
            Action::AskBoth { text } => self.ask_both(&text),
            Action::CloseChat => self.close_chat(),

            Action::SetSharing { on, sure } => {
                self.set_sharing(on, sure);
            }
            Action::StopFriendsJob => self.stop_friends_job(),
            Action::NewScriptKey => return self.new_script_key(),
            Action::DismissLidNotice => self.dismiss_lid_notice(),
            Action::SetLimits { memory_cap_percent, only_on_power } => {
                self.set_limits(memory_cap_percent, only_on_power);
            }

            Action::SetOpenAtLogin { on } => return self.set_open_at_login(on),

            Action::StartSelfTest { steps } => self.start_self_test(steps),
            Action::CancelSelfTest => self.cancel_self_test(),
        }
        Ok(())
    }
}
