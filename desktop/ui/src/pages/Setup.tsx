import { type ReactNode, useState } from "react";
import { act, showLog } from "../api";
import type { SetupView } from "../core";
import { Problem, Switch } from "../ui";

/** Before the pages: the first question, the one-time download, and a copy that can't work. */
function Alone({ title, children }: { title: string; children: ReactNode }) {
  return (
    <main className="alone">
      <div className="strip" data-tauri-drag-region />
      <h1>{title}</h1>
      {children}
    </main>
  );
}

export function Welcome() {
  const [share, setShare] = useState(true);
  return (
    <Alone title="Welcome to PostLab">
      <p className="soft">Fine-tune models on other people's Macs, and let them use yours. PostLab finds the Macs by itself.</p>
      <div className="panel stack">
        <div className="row">
          <h2>Share this Mac</h2>
          <Switch label="Share this Mac" on={share} change={setShare} />
        </div>
        <p className="soft">Others who use PostLab can run fine-tune jobs here, one at a time, while it's plugged in. They can't run programs or see your files. You can turn this off at any time.</p>
      </div>
      <div className="buttons">
        <button type="button" className="primary" onClick={() => act({ do: "begin", page: "newJob", share })}>
          Get started
        </button>
      </div>
      <p className="cap">First, PostLab downloads what it needs (about 200 MB, once). It then opens when you log in and keeps itself up to date.</p>
    </Alone>
  );
}

export function Updating() {
  return (
    <Alone title="Updating PostLab…">
      <p className="soft" role="status">
        PostLab restarts by itself in a moment.
      </p>
    </Alone>
  );
}

export function Setup({ setup }: { setup: SetupView }) {
  const { titles, step, problem, lines } = setup;
  return (
    <Alone title="Setting up PostLab">
      <p className="soft">A one-time download of Python and PyTorch, about 200 MB. It takes a few minutes.</p>
      <ol className="steps panel">
        {titles.map((title, i) => {
          const state = i < step ? "Done" : i > step ? "Waiting" : problem ? "Failed" : "Running";
          return (
            <li key={title} className={state.toLowerCase()} aria-current={i === step ? "step" : undefined}>
              <span>{title}</span>
              <b>{state}</b>
            </li>
          );
        })}
      </ol>
      {problem && (
        <>
          <Problem>
            {titles[step] ?? "Setup"} failed: {problem}
          </Problem>
          <p className="soft">This is usually the internet connection. PostLab tries again by itself, or press Retry once you're online.</p>
        </>
      )}
      <pre tabIndex={0} aria-label="Newest output">
        {lines.join("\n") || (problem ? "(no output)" : "Starting…")}
      </pre>
      {problem && (
        <div className="buttons">
          <button type="button" className="primary" onClick={() => act({ do: "retrySetup" })}>
            Retry
          </button>
          <button type="button" onClick={showLog}>
            Show full log
          </button>
        </div>
      )}
    </Alone>
  );
}

export function Broken({ why }: { why: string }) {
  return (
    <Alone title="PostLab can't start">
      <p role="alert">This copy of PostLab is damaged: {why}.</p>
      <p className="soft">Download it again and replace this one. Your jobs and hosts stay.</p>
    </Alone>
  );
}
