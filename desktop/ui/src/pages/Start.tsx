import { useState } from "react";
import { act } from "../api";
import type { AppView } from "../core";
import { EXAMPLES } from "../examples";
import { Confirm, Copy, Note, Panel, Problem, useProblem } from "../ui";

export function Start({ app }: { app: AppView }) {
  return (
    <div className="stack wide">
      {app.scripts.problem && <Note>{app.scripts.problem}</Note>}
      <div className="halves">
        <Script />
        <div className="stack">
          <Panel title="First time? Install it once">
            <Copy what="the install command" text={app.scripts.install} />
            <p className="cap">In your own Python, 3.11 or newer. Keep PostLab open while you train.</p>
          </Panel>
          <Panel title="Or ask your coding agent">
            <Copy what="the sentence" text="Use PostLab to train Qwen 3 0.6B on support-chats.jsonl so it answers like our support team." />
            <p className="cap">Once, so it knows how:</p>
            <Copy what="the command for your agent" text="postlab skills install" />
          </Panel>
          <OwnCode advanced={app.advanced} />
        </div>
      </div>
      <p className="cap">Whichever way it starts, it shows up in Jobs by itself. The Macs that work on it belong to other people, who could read your examples.</p>
    </div>
  );
}

/** A whole script to begin with. */
function Script() {
  const [file, setFile] = useState(EXAMPLES[0].file);
  const example = EXAMPLES.find((e) => e.file === file) ?? EXAMPLES[0];
  return (
    <Panel title="Start from a script" className="script">
      <p className="soft">It has the loop, the data and the loss, and it's yours to change. PostLab finds the Macs.</p>
      <div className="choices" role="group" aria-label="What it should learn">
        {EXAMPLES.map((e) => (
          <button type="button" key={e.file} aria-pressed={e === example} onClick={() => setFile(e.file)}>
            {e.title}
          </button>
        ))}
      </div>
      <p className="cap">
        Save it as <b>{example.file}</b>:
      </p>
      <Copy key={example.file} what="the script" text={example.code} />
      <p className="cap">{example.needs}</p>
      <pre tabIndex={0}>{example.line}</pre>
      <p className="cap">Then start it:</p>
      <Copy what="the command" text={example.start} />
    </Panel>
  );
}

function OwnCode({ advanced }: { advanced: boolean }) {
  const [asking, setAsking] = useState(false);
  const [problem, attempt] = useProblem();
  return (
    <Panel title="Have a script already?">
      <Copy what="the command for your script" text="postlab start my_script.py" />
      {advanced && (
        <div className="row">
          <p className="cap">PostLab gives scripts its address and key by itself.</p>
          <button type="button" onClick={() => setAsking(true)}>
            New key…
          </button>
        </div>
      )}
      <Problem>{problem}</Problem>
      {asking && (
        <Confirm title="Make a new key for scripts?" yes="New key" close={() => setAsking(false)} confirm={() => attempt(act({ do: "newScriptKey" }))}>
          The old key stops working at once. A script that's running now loses its connection.
        </Confirm>
      )}
    </Panel>
  );
}
