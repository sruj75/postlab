import { useState } from "react";
import { act } from "../api";
import type { SelfTestView } from "../core";
import { Curve } from "../Curve";
import { dateTime } from "../format";
import { ModelText } from "../ModelText";
import { NumberField, Panel } from "../ui";

export function SelfTest({ test, advanced }: { test: SelfTestView; advanced: boolean }) {
  const [steps, setSteps] = useState(50);
  const { last } = test;
  const fresh = !test.running && !test.points.length && test.passed == null;
  return (
    <div className="stack wide">
      <Panel title={fresh ? "Can this Mac train?" : undefined}>
        <p className="soft">
          Trains a small model on this Mac, start to finish, to check that everything works. It takes a few minutes, plus a one-time 300 MB download.
        </p>
        <div className="row">
          <p role="status" className={`val ${test.tone}`}>
            {test.status}
          </p>
          <div className="buttons">
            {advanced && !test.running && <NumberField label="Steps" value={steps} save={(n) => setSteps(Math.min(200, Math.max(5, Math.round(n))))} />}
            {test.running ? (
              <button type="button" className="danger" onClick={() => act({ do: "cancelSelfTest" })}>
                Cancel
              </button>
            ) : (
              <button type="button" className="primary" onClick={() => act({ do: "startSelfTest", steps })}>
                {fresh && !last ? "Run Self-test" : "Run again"}
              </button>
            )}
          </div>
        </div>
        {fresh && last && (
          <p className="cap">
            Last time, {dateTime(last.at)}: {last.passed ? "passed" : "failed"}.
          </p>
        )}
      </Panel>
      {!fresh && (
        <section className="panel hero short" aria-label="Loss">
          <Curve points={test.points} total={test.steps} />
          {!test.points.length && <p className="cap center">{test.running ? "Waiting for the first step…" : "No steps."}</p>}
        </section>
      )}
      {test.checks.length > 0 && (
        <Panel title="What was checked">
          <ul className="checks">
            {test.checks.map((c) => (
              <li key={c.title}>
                <b className={c.passed ? "good" : "bad"}>{c.passed ? "Passed" : "Failed"}</b>
                <span>{c.title}</span>
                <span className="cap">{c.detail}</span>
              </li>
            ))}
          </ul>
          <p className="cap">
            It checks that training works and the model picked up the pirate style. It doesn't check facts: a 0.5B model after 50 steps still gets some wrong.
          </p>
          {advanced && test.report && <p className="cap path">Report saved: {test.report}</p>}
        </Panel>
      )}
      {test.answers.length > 0 && (
        <Panel title="Before and after">
          <p className="cap">Answers stop at 64 tokens, so long ones end mid-sentence.</p>
          {test.answers.map((a) => (
            <div className="stack" key={a.prompt}>
              <p className="asked">{a.prompt}</p>
              <div className="pair">
                <Answer name="Original" text={a.base} pirate={a.basePirate} />
                <Answer name="Fine-tuned" text={a.finetuned} pirate={a.finetunedPirate} />
              </div>
            </div>
          ))}
        </Panel>
      )}
    </div>
  );
}

function Answer({ name, text, pirate }: { name: string; text: string; pirate: boolean }) {
  return (
    <div>
      <h3 className="cap">
        {name}
        {pirate && <span className="yellow"> · counts as pirate speak</span>}
      </h3>
      <ModelText text={text} />
    </div>
  );
}
