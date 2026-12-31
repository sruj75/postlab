//! Everything the page can ask for. A new action works only once it's handled here, and the page
//! gets its exact type (`ui/src/core.ts`).

use serde::Deserialize;

use crate::app::{App, DraftChange};
use crate::settings::Page;

// Not Debug: a link's secret mustn't get into a log.
#[derive(Clone, Deserialize)]
#[cfg_attr(test, derive(ts_rs::TS), ts(export, export_to = "core.ts"))]
#[serde(tag = "do", rename_all = "camelCase", rename_all_fields = "camelCase", deny_unknown_fields)]
pub enum Action {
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
    /// Whoever has that link can't use it any more.
    CancelInvitation {
        id: String,
    },
    /// A link was opened, and the answer to "Connect with …?" is yes.
    Connect,
    /// Or no.
    CloseLink,
    /// Takes that back, or clears it away once it has failed.
    StopWaiting {
        person: String,
    },
    Disconnect {
        person: String,
    },
    /// Makes a link that adds one more Mac to mine.
    AddMac,
    /// No link any more.
    StopAdding,
    RemoveMac {
        person: String,
    },
    /// This Mac is on its own again, or doesn't wait any more to be somebody's.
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
    CancelJob {
        id: String,
    },
    /// Goes on with a recipe's run that was cut off or stopped.
    ContinueJob {
        id: String,
    },
    /// The model is too big for the others alone, and the run asked.
    UseThisMac {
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
            Action::ShowPage { page } => self.show_page(page),
            Action::SetAdvanced { on } => self.set_advanced(on),
            Action::RetrySetup => self.start_setup(),
            Action::StopAsking => self.stop_asking(),

            Action::SetName { name } => return self.set_name(&name),
            Action::CancelInvitation { id } => return self.cancel_invitation(&id),
            Action::Connect => return self.connect(),
            Action::CloseLink => self.close_link(),
            Action::StopWaiting { person } => return self.stop_waiting(&person),
            Action::Disconnect { person } => return self.disconnect(&person),
            Action::AddMac => return self.add_mac(),
            Action::StopAdding => return self.stop_adding(),
            Action::RemoveMac { person } => return self.remove_mac(&person),
            Action::LeaveMain => return self.leave_main(),

            Action::ChangeDraft { change } => self.change_draft(change),
            Action::UseSample => self.use_sample(),
            Action::Train => self.train(),

            Action::OpenJob { id } => self.open_job(id),
            Action::CancelJob { id } => self.cancel_job(&id),
            Action::UseThisMac { id } => self.use_this_mac(&id),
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
