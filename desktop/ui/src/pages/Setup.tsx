import type { ReactNode } from "react";
import { act, showLog } from "../api";
import type { NetworkView, SetupView } from "../core";
import { Problem } from "../ui";
import { AskToConnect } from "./Connect";
import { ReportButton } from "./Report";

/** Before the pages: the one-time download, and a copy that can't work. */
function Alone({ title, children }: { title: string; children: ReactNode }) {
  return (
    <main className="alone">
      <div className="strip" data-tauri-drag-region />
      <h1>{title}</h1>
      {children}
    </main>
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

/** `first`: the very first install; otherwise it's after an update. */
export function Setup({ setup, network, first }: { setup: SetupView; network: NetworkView; first: boolean }) {
  const { titles, step, problem, lines } = setup;
  const joins = first ? network.waiting : [];
  return (
    <Alone title={first ? "Welcome to PostLab" : "Setting up PostLab"}>
      <p className="soft">{first ? "Train models on your friends' idle Macs." : "It takes a few minutes."}</p>
      {joins.map(({ person, name, problem }) => (
        <p key={person} role="status">
          {problem ?? `You're connected with ${name} once this is done and both Macs are on.`}
        </p>
      ))}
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
          <ReportButton />
        </div>
      )}
      {first && (
        <>
          <p className="cap">A one-time download of about 200 MB. PostLab then opens when you log in and keeps itself up to date.</p>
          <p className="cap">People you connect with can use this Mac while it's plugged in, one run at a time. They can't run programs or see your files. You can turn that off under Share.</p>
        </>
      )}
      {network.asking && <AskToConnect asking={network.asking} />}
    </Alone>
  );
}

export function Broken({ why }: { why: string }) {
  return (
    <Alone title="PostLab can't start">
      <p role="alert">This copy of PostLab is damaged: {why}.</p>
      <p className="soft">Download it again and replace this one. Your jobs and connections stay.</p>
      <div className="buttons">
        <ReportButton />
      </div>
    </Alone>
  );
}
