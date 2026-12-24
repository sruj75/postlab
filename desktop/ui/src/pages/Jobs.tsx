import { useState } from "react";
import { act, showJob } from "../api";
import type { JobRow } from "../core";
import { dateTime, loss } from "../format";
import { Confirm, Panel, Problem, useProblem } from "../ui";

export function Jobs({ jobs }: { jobs: JobRow[] }) {
  const [deleting, setDeleting] = useState<JobRow | null>(null);
  const [problem, attempt] = useProblem();
  if (!jobs.length)
    return (
      <Panel title="No fine-tunes yet" className="empty">
        <p className="soft">What you train shows up here, with its result.</p>
        <button type="button" className="primary" onClick={() => act({ do: "showPage", page: "newJob" })}>
          New fine-tune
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
              <b>{job.dataset}</b>
              <span className="cap">
                {job.model} on {job.host} · {dateTime(job.createdAt)}
              </span>
              {job.unfinished && <span className="cap yellow">Its data is still on {job.host}. Open it to finish.</span>}
            </button>
            <div className="end">
              <b className={job.tone}>{job.status}</b>
              {job.finalLoss != null && <span className="cap">loss {loss(job.finalLoss)}</span>}
            </div>
            <button type="button" aria-label={`Show ${job.dataset} in Finder`} onClick={() => showJob(job.id)}>
              Show
            </button>
            <button type="button" className="danger" aria-label={`Delete ${job.dataset}`} disabled={job.status === "Running"} onClick={() => setDeleting(job)}>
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
