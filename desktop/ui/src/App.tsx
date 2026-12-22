import { useEffect } from "react";
import { act, type View } from "./api";
import type { AppView, Page } from "./core";
import { Icon } from "./icons";
import { Hosts } from "./pages/Hosts";
import { JobPage } from "./pages/Job";
import { Jobs } from "./pages/Jobs";
import { NewJob } from "./pages/NewJob";
import { SelfTest } from "./pages/SelfTest";
import { Broken, Setup, Welcome } from "./pages/Setup";
import { Share } from "./pages/Share";
import { Confirm } from "./ui";

const PAGES: { page: Page; name: string; title: string }[] = [
  { page: "newJob", name: "Fine-tune", title: "New fine-tune" },
  { page: "jobs", name: "Jobs", title: "Jobs" },
  { page: "hosts", name: "Hosts", title: "Hosts" },
  { page: "share", name: "Share", title: "Share this Mac" },
  { page: "selfTest", name: "Self-test", title: "Self-test" },
];

const show = (page: Page) => void act({ do: "showPage", page });

export function App({ view }: { view: View }) {
  const { app } = view;
  if (app.broken) return <Broken why={app.broken} />;
  if (app.screen === "welcome") return <Welcome />;
  if (app.screen === "setup" && app.setup) return <Setup setup={app.setup} />;
  return <Home view={view} />;
}

function Home({ view }: { view: View }) {
  const { app, job } = view;
  useEffect(() => {
    const pressed = (e: KeyboardEvent) => {
      if (!e.metaKey || e.ctrlKey || e.altKey || e.shiftKey) return;
      const page = e.key === "," ? "share" : PAGES[Number(e.key) - 1]?.page;
      if (!page) return;
      e.preventDefault();
      show(page);
    };
    addEventListener("keydown", pressed);
    return () => removeEventListener("keydown", pressed);
  }, []);

  const open = app.page === "jobs" ? job : null;
  return (
    <div className="window">
      <Rail app={app} />
      <main>
        <header data-tauri-drag-region>
          {open && (
            <button type="button" onClick={() => act({ do: "openJob", id: null })}>
              All jobs
            </button>
          )}
          <h1 data-tauri-drag-region>{open ? open.dataset : PAGES.find((p) => p.page === app.page)?.title}</h1>
          <div className="seg" role="group" aria-label="Detail">
            {[false, true].map((on) => (
              <button type="button" key={String(on)} aria-pressed={app.advanced === on} onClick={() => act({ do: "setAdvanced", on })}>
                {on ? "Advanced" : "Basic"}
              </button>
            ))}
          </div>
        </header>
        <div className="page" key={open?.id ?? app.page} tabIndex={0} role="region" aria-label="Page">
          <Current view={view} />
        </div>
      </main>
      <Asked view={view} />
    </div>
  );
}

function Current({ view }: { view: View }) {
  const { app, hosts, draft, jobs, job, chat, share, selfTest } = view;
  const { advanced } = app;
  switch (app.page) {
    case "newJob":
      return <NewJob draft={draft} hosts={hosts} advanced={advanced} />;
    case "jobs":
      return job ? <JobPage job={job} hosts={hosts} chat={chat} advanced={advanced} /> : <Jobs jobs={jobs} />;
    case "hosts":
      return <Hosts hosts={hosts} advanced={advanced} />;
    case "share":
      return <Share share={share} selfTest={selfTest} advanced={advanced} />;
    case "selfTest":
      return <SelfTest test={selfTest} advanced={advanced} />;
  }
}

function Rail({ app }: { app: AppView }) {
  const badges: Partial<Record<Page, string | null>> = {
    jobs: app.jobRunning ? "Running" : null,
    share: app.shareBadge,
    selfTest: app.selfTestRunning ? "Running" : null,
  };
  return (
    <nav aria-label="Pages" data-tauri-drag-region>
      {PAGES.map(({ page, name }) => (
        <button type="button" key={page} aria-current={app.page === page ? "page" : undefined} onClick={() => show(page)}>
          <Icon name={page} />
          {name}
          {badges[page] && <span className="tag">{badges[page]}</span>}
        </button>
      ))}
    </nav>
  );
}

/** What the menu bar or the switch wants a yes for. */
function Asked({ view: { app, share } }: { view: View }) {
  const close = () => void act({ do: "stopAsking" });
  if (app.ask === "stopSharing")
    return (
      <Confirm title="Stop sharing this Mac?" yes="Stop sharing" close={close} confirm={() => act({ do: "setSharing", on: false, sure: true })}>
        Your friend's job is still open. It ends, and they'll see that you stopped it.
      </Confirm>
    );
  if (app.ask === "stopJob" && share.job)
    return (
      <Confirm title="Stop your friend's job?" yes="Stop job" close={close} confirm={() => act({ do: "stopFriendsJob" })}>
        They'll see that you stopped it. This Mac stays shared and can take another job.
      </Confirm>
    );
  return null;
}
