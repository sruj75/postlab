import { type ReactNode, useState } from "react";
import { act, showLog } from "../api";
import type { AskingView, ConnectionsView, SetupView } from "../core";
import { Problem, Switch, useProblem } from "../ui";
import { NameField, YourLink } from "./Connections";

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

/** A link was opened before PostLab was ready for it. */
const Later = ({ asking }: { asking: AskingView | null }) => asking?.name && <p role="status">Once it's ready, PostLab asks whether to {asking.addsMac ? `make this one of ${asking.name}'s Macs` : `connect with ${asking.name}`}.</p>;

export function Welcome({ asking }: { asking: AskingView | null }) {
  const [name, setName] = useState("");
  const [share, setShare] = useState(true);
  const [problem, attempt] = useProblem();
  const begin = async () => {
    if (!asking?.addsMac) await act({ do: "setName", name });
    await act({ do: "begin", page: asking ? "connections" : "start", share });
  };
  return (
    <Alone title="Welcome to PostLab">
      <p className="soft">Train models on your friends' idle Macs, and let them use yours. You connect with people you know: one asks, the other accepts.</p>
      <Later asking={asking} />
      {!asking?.addsMac && (
        <div className="panel stack">
          <NameField name={name} change={setName} />
          <p className="cap">Only people you connect with see it. There's no account.</p>
        </div>
      )}
      <div className="panel stack">
        <div className="row">
          <h2>Share this Mac</h2>
          <Switch label="Share this Mac" on={share} change={setShare} />
        </div>
        <p className="soft">Your connections can use it, one run at a time, while it's plugged in. They can't run programs or see your files. Until you're connected with someone, nobody can.</p>
      </div>
      <div className="buttons">
        <button type="button" className="primary" disabled={!asking?.addsMac && !name.trim()} onClick={() => attempt(begin())}>
          Get started
        </button>
      </div>
      <Problem>{problem}</Problem>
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

export function Setup({ setup, connections }: { setup: SetupView; connections: ConnectionsView }) {
  const { titles, step, problem, lines } = setup;
  return (
    <Alone title="Setting up PostLab">
      <p className="soft">A one-time download of Python and PyTorch, about 200 MB. It takes a few minutes.</p>
      <Later asking={connections.asking} />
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
            {titles[step] ?? "Setup"} failed: {problem}.
          </Problem>
          <p className="soft">PostLab tries again by itself, or press Retry.</p>
        </>
      )}
      <pre tabIndex={0} role="region" aria-label="Newest output">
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
      {connections.link && (
        <YourLink connections={connections} only>
          Meanwhile, send it to a friend. It only lets them ask: nobody is connected until you accept.
        </YourLink>
      )}
    </Alone>
  );
}

export function Broken({ why }: { why: string }) {
  return (
    <Alone title="PostLab can't start">
      <p role="alert">This copy of PostLab is damaged: {why}.</p>
      <p className="soft">Download it again and replace this one. Your jobs and connections stay.</p>
    </Alone>
  );
}
