//! The menu bar item, a remote for the window, and the app's own menu (SPEC-app-window).

use std::path::PathBuf;
use std::sync::Mutex;

use postlab_core::app::{App, Ask};
use postlab_core::platform;
use postlab_core::settings::Page;
use postlab_core::view::MenuView;
use tauri::menu::{CheckMenuItem, HELP_SUBMENU_ID, IsMenuItem, Menu, MenuEvent, MenuItem, PredefinedMenuItem};
use tauri::{AppHandle, Manager};

use crate::icon::MenuBarIcon;
use crate::{open_window, quit};

/// The pages, in the order of the window.
const PAGES: [(&str, &str, Page); 4] = [
    ("page1", "Start training", Page::Start),
    ("page2", "Jobs", Page::Jobs),
    ("page3", "Network", Page::Network),
    ("page4", "Share this Mac", Page::Share),
];

const HELP: [(&str, &str); 2] = [("help", "If something goes wrong"), ("report", "Copy report…")];
const HELP_PAGE: &str = "https://github.com/sruj75/postlab/blob/main/docs/help.md";

/// Settings… (⌘,) opens the page with this Mac's settings; ⌘1 to ⌘4 switch pages.
pub fn app_menu(app: &AppHandle) -> tauri::Result<Menu<tauri::Wry>> {
    let menu = Menu::default(app)?;
    for (index, submenu) in menu.items()?.iter().filter_map(|item| item.as_submenu()).enumerate() {
        if index == 0 {
            let settings = MenuItem::with_id(app, "settings", "Settings…", true, Some("CmdOrCtrl+,"))?;
            submenu.insert_items(&[&settings, &PredefinedMenuItem::separator(app)?], 2)?;
        } else if submenu.id() == HELP_SUBMENU_ID {
            for (id, title) in HELP {
                submenu.append(&MenuItem::with_id(app, id, title, true, None::<&str>)?)?;
            }
            // Not in a build without build-app.sh.
            let there = licences().is_some();
            submenu.append(&MenuItem::with_id(app, "licences", "Licences", there, None::<&str>)?)?;
        } else if submenu.text()? == "View" {
            submenu.insert(&PredefinedMenuItem::separator(app)?, 0)?;
            for (index, (id, title, _)) in PAGES.iter().enumerate().rev() {
                let key = format!("CmdOrCtrl+{}", index + 1);
                submenu.insert(&MenuItem::with_id(app, id, title, true, Some(key))?, 0)?;
            }
        }
    }
    Ok(menu)
}

/// From where the program is: the menu is made before Tauri knows its own folders.
fn licences() -> Option<PathBuf> {
    let program = std::env::current_exe().ok()?;
    let file = program.parent()?.parent()?.join("Resources/licences.txt");
    file.exists().then_some(file)
}

/// Every menu's items end up here.
pub fn chosen(app: &AppHandle, event: &MenuEvent) {
    let core = app.state::<App>();
    let id = event.id().as_ref();
    match id {
        "share" => {
            if core.set_sharing(!core.is_sharing(), false) {
                app.state::<Status>().show_again(app); // the click ticked it already
            } else {
                open_window(app);
            }
        }
        "stop" => {
            core.ask(Ask::StopJob);
            open_window(app);
        }
        "help" => platform::open_page(HELP_PAGE),
        "report" => {
            core.ask(Ask::Report);
            open_window(app);
        }
        "licences" => {
            if let Some(file) = licences() {
                platform::open_page(&file.display().to_string());
            }
        }
        "open" => open_window(app),
        "quit" => quit::quit(app),
        "settings" => show(app, Page::Share),
        _ => {
            if let Some((_, _, page)) = PAGES.iter().find(|(page, _, _)| *page == id) {
                show(app, *page);
            }
        }
    }
}

pub fn show(app: &AppHandle, page: Page) {
    app.state::<App>().show_page(page);
    open_window(app);
}

/// The menu bar item.
pub struct Status {
    icon: MenuBarIcon,
    shown: Mutex<Option<(MenuView, Items)>>,
}

struct Items {
    state: MenuItem<tauri::Wry>,
    own_job: Option<MenuItem<tauri::Wry>>,
    share: CheckMenuItem<tauri::Wry>,
}

impl Status {
    pub fn new(app: &AppHandle) -> tauri::Result<Self> {
        Ok(Self { icon: MenuBarIcon::new(app)?, shown: Mutex::default() })
    }

    /// On the main thread.
    pub fn show(&self, app: &AppHandle, view: MenuView) -> tauri::Result<()> {
        let mut shown = self.shown.lock().unwrap_or_else(|e| e.into_inner());
        let lines = |view: &MenuView| (view.own_job.is_some(), view.friends_job);
        // A new menu closes the open one, so only when it has other lines.
        let items = match shown.take() {
            Some((old, items)) if lines(&old) == lines(&view) => {
                items.update(&view)?;
                items
            }
            _ => self.build(app, &view)?,
        };
        self.icon.show(app, view.icon)?;
        self.icon.describe(format!("PostLab: {}", view.state))?;
        *shown = Some((view, items));
        Ok(())
    }

    fn show_again(&self, app: &AppHandle) {
        let view = self.shown.lock().unwrap_or_else(|e| e.into_inner()).as_ref().map(|(view, _)| view.clone());
        if let Some(view) = view {
            let _ = self.show(app, view);
        }
    }

    fn build(&self, app: &AppHandle, view: &MenuView) -> tauri::Result<Items> {
        let item = |id: &str, text: &str, on: bool| MenuItem::with_id(app, id, text, on, None::<&str>);
        let line = || PredefinedMenuItem::separator(app);
        let items = Items {
            state: item("state", &view.state, false)?,
            own_job: view.own_job.as_ref().map(|text| item("own", text, false)).transpose()?,
            share: CheckMenuItem::with_id(app, "share", "Share this Mac", view.can_share, view.sharing, None::<&str>)?,
        };
        let stop = view.friends_job.then(|| item("stop", "Stop job…", true)).transpose()?;
        let (open, quit) = (item("open", "Open PostLab", true)?, item("quit", "Quit PostLab", true)?);
        let (first, second) = (line()?, line()?);

        let mut all: Vec<&dyn IsMenuItem<_>> = vec![&items.state];
        all.extend(items.own_job.iter().map(|item| item as &dyn IsMenuItem<_>));
        all.extend([&first as &dyn IsMenuItem<_>, &items.share]);
        all.extend(stop.iter().map(|item| item as &dyn IsMenuItem<_>));
        all.extend([&second as &dyn IsMenuItem<_>, &open, &quit]);
        self.icon.set_menu(Menu::with_items(app, &all)?)?;
        Ok(items)
    }
}

impl Items {
    fn update(&self, view: &MenuView) -> tauri::Result<()> {
        self.state.set_text(&view.state)?;
        if let (Some(item), Some(text)) = (&self.own_job, &view.own_job) {
            item.set_text(text)?;
        }
        self.share.set_enabled(view.can_share)?;
        self.share.set_checked(view.sharing)
    }
}
