import { useState } from "react";
import { act, showJob } from "../api";
import type { JobRow } from "../core";
import { Spark } from "../Curve";
import { dateTime, loss, nameOf } from "../format";
import { Confirm, Panel, Problem, useProblem } from "../ui";

export function Jobs({ jobs }: { jobs: JobRow[] }) {
  const [deleting, setDeleting] = useState<JobRow | null>(null);
  const [problem, attempt] = useProblem();
  if (!jobs.length)
    return (
      <Panel title="Nothing trained yet" className="empty">
        <p className="soft">What you train shows up here, with its result.</p>
        <button type="button" className="primary" onClick={() => act({ do: "showPage", page: "start" })}>
          Start training
        </button>
      </Panel>
    );
  return (
    <div className="stack wide">
      <Problem>{problem}</Problem>
      <ul className="list">
        {jobs.map((job) => (
          <li className="panel entry" key={job.id}>
            <button type="button" className="open" onClick={() => act({ do: "openJob", id: job.id })}>
              <b>{nameOf(job)}</b>
              <span className="cap">
                {job.isCode && `${job.isRecipe ? "From a recipe" : "From your code"} · `}
                {job.model}
                {job.host && ` on ${job.host}`} · {dateTime(job.createdAt)}
              </span>
              {job.unfinished && <span className="cap yellow">Its data is still on {job.host}. Open it to finish.</span>}
            </button>
            <Spark values={job.curve} />
            <div className="end">
              <b className={job.tone}>{job.status}</b>
              {job.step > 0 && (
                <span className="cap">
                  Step {job.step}
                  {job.reward != null ? `, reward ${loss(job.reward)}` : job.loss != null && `, loss ${loss(job.loss)}`}
                </span>
              )}
            </div>
            <button type="button" aria-label={`Show in Finder: ${nameOf(job)}`} onClick={() => showJob(job.id)}>
              Show in Finder
            </button>
            <button type="button" className="danger" aria-label={`Delete ${nameOf(job)}`} disabled={job.running} onClick={() => setDeleting(job)}>
              Delete…
            </button>
          </li>
        ))}
      </ul>
      {deleting && (
        <Confirm title="Delete this job's folder?" yes="Delete" close={() => setDeleting(null)} confirm={() => attempt(act({ do: "deleteJob", id: deleting.id }))}>
          The adapter and the progress log on this Mac are removed.
          {deleting.unfinished && ` Its data on ${deleting.host} stays for up to 24 hours: finish the job first to delete it now.`}
        </Confirm>
      )}
    </div>
  );
}
