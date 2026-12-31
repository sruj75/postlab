import { useEffect, useState } from "react";
import { act, report } from "../api";
import { CopyButton, Dialog, Problem, useProblem } from "../ui";

/** From the Help menu, and from where something failed. */
export function Report() {
  const [text, setText] = useState<string | null>(null);
  const [problem, attempt] = useProblem();
  useEffect(() => void attempt(report().then(setText)), []);
  return (
    <Dialog title="Copy report" close={() => void act({ do: "stopAsking" })} cross>
      <p className="soft">For whoever helps you with a problem. Names, keys, links and your examples aren't in it. Read it before you send it: PostLab only copies it.</p>
      <pre tabIndex={0} role="region" aria-label="Report">
        {text ?? "One moment…"}
      </pre>
      <Problem>{problem}</Problem>
      <div className="buttons end">{text != null && <CopyButton what="the report" text={text} className="primary" />}</div>
    </Dialog>
  );
}

export function ReportButton() {
  return (
    <button type="button" onClick={() => act({ do: "showReport" })}>
      Copy report…
    </button>
  );
}
