import { useEffect, useRef } from "react";
import { act, updateNow, type View } from "./api";
import type { AppView, Page, Tone } from "./core";
import { nameOf } from "./format";
import { Icon } from "./icons";
import { JobPage } from "./pages/Job";
import { Jobs } from "./pages/Jobs";
import { AskToConnect, Network } from "./pages/Network";
import { NewJob } from "./pages/NewJob";
import { SelfTest } from "./pages/SelfTest";
import { Broken, Setup, Updating } from "./pages/Setup";
import { Share } from "./pages/Share";
import { Start } from "./pages/Start";
import { Confirm, Note } from "./ui";

const PAGES: { page: Exclude<Page, "newJob">; name: string; title: string }[] = [
  { page: "start", name: "Start", title: "Start training" },
  { page: "jobs", name: "Jobs", title: "Jobs" },
  { page: "network", name: "Network", title: "Network" },
  { page: "share", name: "Share", title: "Share this Mac" },
  { page: "selfTest", name: "Self-test", title: "Self-test" },
];
// The form has no place of its own: Start leads there.
const titleOf = (page: Page) => (page === "newJob" ? "New fine-tune" : PAGES.find((p) => p.page === page)?.title);

const show = (page: Page) => void act({ do: "showPage", page });

export function App({ view }: { view: View }) {
  const { app } = view;
  if (app.updating) return <Updating />;
  if (app.broken) return <Broken why={app.broken} />;
  if (app.screen !== "home" && app.setup) return <Setup setup={app.setup} network={view.network} first={app.screen === "welcome"} />;
  return <Home view={view} />;
}

function Home({ view }: { view: View }) {
  const { app, job } = view;
  const open = app.page === "jobs" ? job : null;
  const page = useRef<HTMLDivElement>(null);
  const focused = useRef<Element | null>(null);
  useEffect(() => {
    const keep = () => {
      focused.current = document.activeElement;
    };
    document.addEventListener("focusin", keep);
    return () => document.removeEventListener("focusin", keep);
  }, []);
  // What had the focus may be gone, like a link that was cancelled. The next Tab goes on from here.
  useEffect(() => {
    if (document.activeElement === document.body && focused.current?.isConnected === false) page.current?.focus({ preventScroll: true, focusVisible: false });
  });
  return (
    <div className="window">
      <Rail app={app} tone={view.share.tone} />
      <main>
        <header data-tauri-drag-region>
          {app.page === "newJob" && (
            <button type="button" onClick={() => show("start")}>
              Back
            </button>
          )}
          {open && (
            <button type="button" onClick={() => act({ do: "openJob", id: null })}>
              All jobs
            </button>
          )}
          <h1 data-tauri-drag-region>
            {open ? nameOf(open) : titleOf(app.page)}
            {open?.isCode && <span className="cap"> {open.recipeRun ? "From a recipe" : "From your code"}</span>}
          </h1>
          <div className="seg" role="group" aria-label="Detail">
            {[false, true].map((on) => (
              <button type="button" key={String(on)} aria-pressed={app.advanced === on} onClick={() => act({ do: "setAdvanced", on })}>
                {on ? "Advanced" : "Basic"}
              </button>
            ))}
          </div>
        </header>
        {app.update && (
          <Note
            action={
              <button type="button" disabled={!app.update.can} onClick={updateNow}>
                Update now
              </button>
            }
          >
            PostLab {app.update.version} is ready. {app.update.text}
          </Note>
        )}
        <div className="page" ref={page} key={open?.id ?? app.page} tabIndex={0} role="region" aria-label="Page">
          <Current view={view} />
        </div>
      </main>
      <Asked view={view} />
    </div>
  );
}

function Current({ view }: { view: View }) {
  const { app, network, hosts, draft, jobs, job, chat, share, selfTest } = view;
  const { advanced } = app;
  switch (app.page) {
    case "start":
      return <Start draft={draft} app={app} />;
    case "newJob":
      return <NewJob draft={draft} hosts={hosts} app={app} />;
    case "jobs":
      return job ? <JobPage job={job} hosts={hosts} chat={chat} advanced={advanced} /> : <Jobs jobs={jobs} />;
    case "network":
      return <Network network={network} hosts={hosts} advanced={advanced} />;
    case "share":
      return <Share share={share} selfTest={selfTest} network={network} advanced={advanced} />;
    case "selfTest":
      return <SelfTest test={selfTest} advanced={advanced} />;
  }
}

function Rail({ app, tone }: { app: AppView; tone: Tone }) {
  const badges: Partial<Record<Page, string | null>> = {
    jobs: app.jobRunning ? "Running" : null,
    share: app.shareBadge,
    selfTest: app.selfTestRunning ? "Running" : null,
  };
  return (
    <nav aria-label="Pages" data-tauri-drag-region>
      {PAGES.map(({ page, name }) => (
        <button type="button" key={page} aria-current={app.page === page || (page === "start" && app.page === "newJob") ? "page" : undefined} onClick={() => show(page)}>
          <Icon name={page} />
          {name}
          {badges[page] && <span className={`tag ${page === "share" && tone !== "plain" ? tone : ""}`}>{badges[page]}</span>}
        </button>
      ))}
    </nav>
  );
}

/** What a link, the menu bar or the switch wants a yes for. */
function Asked({ view: { app, network, share } }: { view: View }) {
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
  if (network.asking) return <AskToConnect asking={network.asking} network={network} />;
  return null;
}
