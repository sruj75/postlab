import type { ReactNode } from "react";
import { act, showLog } from "../api";
import type { SetupView } from "../core";
import { Problem } from "../ui";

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
  return (
    <Alone title="Welcome to PostLab">
      <p className="soft">Fine-tune models on a friend's Mac, or lend them yours. Where do you want to start?</p>
      <div className="choices">
        <button type="button" onClick={() => act({ do: "begin", page: "hosts" })}>
          Fine-tune on a friend's Mac
          <span>Send a job, get the trained adapter back.</span>
        </button>
        <button type="button" onClick={() => act({ do: "begin", page: "share" })}>
          Share this Mac
          <span>Let a friend run fine-tune jobs on it while you're not using it.</span>
        </button>
      </div>
      <p className="cap">You can do both at any time. First, PostLab downloads what it needs (about 200 MB, once).</p>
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
          <p className="soft">This is usually the internet connection. Check you're online, then press Retry.</p>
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
