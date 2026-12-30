// A run that learns from its own answers: who writes them, and some of them with what they earned.
import { useEffect, useState } from "react";
import { answersOf } from "../api";
import type { AnswersView, JobView, WritingView } from "../core";
import { ModelText } from "../ModelText";
import { Panel, Table } from "../ui";

export function WhoWrites({ job, writing, advanced }: { job: JobView; writing: WritingView; advanced: boolean }) {
  const now = job.running && writing.step > job.step;
  const several = writing.macs.length > 1;
  return (
    <Panel title={now ? `Writing answers for step ${writing.step}` : `The answers of step ${writing.step}`}>
      <p className="soft">
        {writing.answers.toLocaleString()} {writing.answers === 1 ? "answer" : "answers"}
        {now && " so far"}, about {Math.round(writing.length).toLocaleString()} tokens each. {writing.ended === 100 ? "All ended by themselves." : `${writing.ended}% ended by themselves; the others got too long.`}
      </p>
      <Table
        name="Who wrote them"
        head={["Mac", "Answers", ...(advanced ? ["Tokens per second", "New weights there after"] : [])]}
        rows={() => writing.macs.map((mac) => [mac.name, mac.answers, ...(advanced ? [Math.round(mac.tokensPerSecond), mac.weightsSeconds == null ? "–" : `${mac.weightsSeconds.toFixed(1)} s`] : [])])}
      />
      {several && <p className="cap">Each Mac gets as many as let all of them be done at the same time.</p>}
    </Panel>
  );
}

const strongly = (strength: number) => (strength > 0 ? "rewarded" : strength < 0 ? "discouraged" : "neither");

export function LearnedFrom({ job, learnsWith, first }: { job: JobView; learnsWith: string; first?: AnswersView }) {
  const [step, setStep] = useState<number | null>(null); // none: always the newest
  const [view, setView] = useState<AnswersView | null>(first ?? null);
  useEffect(() => {
    let here = true;
    answersOf(job.id, step).then((found) => here && setView(found), () => {});
    return () => {
      here = false;
    };
  }, [job.id, job.step, step]);
  if (!view?.questions.length) return null;
  const at = view.steps.indexOf(view.step);
  const newest = at === view.steps.length - 1;
  return (
    <Panel title="What it learned from">
      <div className="row">
        <p className="soft">
          Some answers of step {view.step}, and how strongly each was rewarded or discouraged. {view.leftOut > 0 && `${view.leftOut.toLocaleString()} more aren't shown.`}
        </p>
        <div className="buttons">
          <button type="button" disabled={at <= 0} onClick={() => setStep(view.steps[at - 1])}>
            Step before
          </button>
          <button type="button" disabled={newest} onClick={() => setStep(at + 2 < view.steps.length ? view.steps[at + 1] : null)}>
            Step after
          </button>
        </div>
      </div>
      {view.questions.map((q, i) => (
        <details key={`${view.step} ${i}`} className="question" open={i === 0}>
          <summary>{q.question}</summary>
          <ul className="plain stack">
            {q.answers.map((a, j) => (
              <li key={j} className="written">
                <span className={`val ${a.strength > 0 ? "good" : a.strength < 0 ? "warn" : ""}`}>
                  {a.strength > 0 && "+"}
                  {Number(a.strength.toPrecision(2))} <span className="cap">{strongly(a.strength)}</span>
                </span>
                <ModelText text={a.text || "(nothing)"} />
              </li>
            ))}
          </ul>
        </details>
      ))}
      <p className="cap">It learns with: {learnsWith}. These answers are only on this Mac.</p>
    </Panel>
  );
}
