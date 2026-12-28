import { useEffect, useRef, useState } from "react";
import { act, logTail, saveAdapter, showJob } from "../api";
import type { ChatView, Compare, HostView, JobSettings, JobView } from "../core";
import { Curve } from "../Curve";
import { Dial } from "../Dial";
import { clock, dateTime, loss, rate, roughly } from "../format";
import { HostCard } from "../HostCard";
import { ModelText } from "../ModelText";
import { Confirm, Note, Panel, Problem, Reading, Readings, useNow, useProblem } from "../ui";

type Props = { job: JobView; hosts: HostView[]; chat: ChatView | null; advanced: boolean };

export function JobPage({ job, hosts, chat, advanced }: Props) {
  const host = hosts.find((h) => h.id === job.hostId);
  return (
    <div className="grid job">
      {chat?.jobId === job.id ? <TryIt chat={chat} /> : <Hero job={job} advanced={advanced} />}
      <div className="stack wide">
        {job.done ? <Result job={job} trying={chat?.jobId === job.id} /> : <Telemetry job={job} advanced={advanced} />}
        {job.answers.length > 0 && <Answers answers={job.answers} />}
        {advanced && <Details job={job} />}
      </div>
      <HostCard name={job.hostName} host={host} advanced={advanced} />
      <Dial step={job.step} total={job.totalSteps ?? job.settings.steps ?? 0} />
    </div>
  );
}

function Hero({ job, advanced }: { job: JobView; advanced: boolean }) {
  const now = useNow(job.running);
  const seconds = job.running ? (now - job.createdAt) / 1000 : job.seconds;
  const total = job.totalSteps ?? job.settings.steps ?? 0;
  return (
    <section className="panel hero" aria-label="Loss">
      <Curve points={job.points} total={total} checkpoints={advanced ? job.checkpoints : []} left={214} top={76} />
      <div className="side">
        <span className="pill">{job.model}</span>
        <dl className="stack">
          <div>
            <dt className="cap">{job.running ? "Loss now" : "Last loss"}</dt>
            <dd className="big yellow">{job.loss == null ? "–" : loss(job.loss)}</dd>
          </div>
          <Reading name="Started at" value={job.firstLoss == null ? "–" : loss(job.firstLoss)} />
        </dl>
        <p className={`val ${job.trendTone}`}>{job.trend}</p>
        <p className="cap">{advanced ? "Mean loss per weighted token" : "Lower means fewer mistakes on your examples."}</p>
      </div>
      <div className="corner">
        {job.running && (
          <button type="button" className="danger" disabled={job.cancelling} onClick={() => act({ do: "cancelJob" })}>
            Cancel
          </button>
        )}
        <div className="state">
          <span role="status">
            <span className={`dot ${job.running && job.tone !== "warn" ? "live" : job.tone}`} />
            {job.status}
          </span>
          {seconds != null && ` · ${clock(seconds)}`}
        </div>
      </div>
    </section>
  );
}

function Telemetry({ job, advanced }: { job: JobView; advanced: boolean }) {
  const { settings } = job;
  const left = job.running && job.secondsLeft != null ? `about ${roughly(job.secondsLeft)}` : "–";
  return (
    <Panel>
      {job.failure && (
        <div role="alert">
          <h2 className="bad">It stopped: {job.failure.text}</h2>
          {advanced && <p className="cap">Error code: {job.failure.code}</p>}
        </div>
      )}
      <Readings>
        <Reading name="Progress" value={job.progress} />
        <Reading name="Time left" value={left} />
        <Reading name="Examples" value={job.examples ?? "–"} />
        <Reading name="Dataset" value={job.dataset} />
        {advanced && (
          <>
            <Reading name="Speed" value={job.tokensPerSecond == null ? "–" : `${Math.round(job.tokensPerSecond)} tok/s`} />
            <Settings settings={settings} />
          </>
        )}
      </Readings>
      {job.downloaded != null && <progress value={job.downloaded} aria-label="Adapter download" />}
      {job.notes.map((note) => (
        <Note key={note}>{note}</Note>
      ))}
      <hr />
      <div className="row">
        <p className="cap">
          {job.running ? "You can close this window. Training carries on while PostLab is open." : `Started ${dateTime(job.createdAt)}`}
        </p>
        {!job.running && (
          <button type="button" onClick={() => act({ do: "showPage", page: "newJob" })}>
            New fine-tune
          </button>
        )}
      </div>
    </Panel>
  );
}

/** Older jobs didn't write all of these down. */
function Settings({ settings }: { settings: JobSettings }) {
  return (
    <>
      <Reading name="Batch size" value={settings.batchSize ?? "–"} />
      <Reading name="Learning rate" value={settings.learningRate == null ? "–" : rate(settings.learningRate)} />
      <Reading name="LoRA rank" value={settings.rank ?? "–"} />
    </>
  );
}

function Result({ job, trying }: { job: JobView; trying: boolean }) {
  const [sure, setSure] = useState(false);
  const [saved, setSaved] = useState<string | null>(null);
  const [problem, attempt] = useProblem();
  const { result } = job;
  const change = job.firstLoss != null && job.loss != null ? `: loss ${loss(job.firstLoss)} → ${loss(job.loss)}` : "";
  const ready = result?.reachable && !result.finishing;
  return (
    <Panel title={`Your model is ready${change}`}>
      {result && <p className="cap">{result.text}</p>}
      <div className="buttons">
        {result && !result.finished && (
          <button type="button" className="primary" disabled={!result.canTry || !ready || trying} onClick={() => attempt(act({ do: "openChat", id: job.id }))}>
            Try it
          </button>
        )}
        {job.hasAdapter && (
          <>
            <button type="button" onClick={async () => setSaved((await attempt(saveAdapter(job.id))) ?? null)}>
              Save adapter…
            </button>
            <button type="button" onClick={() => showJob(job.id)}>
              Show in Finder
            </button>
          </>
        )}
        {result && !result.finished && (
          <button type="button" disabled={!ready} onClick={() => setSure(true)}>
            {result.finishing ? "Finishing…" : "Finish and free the host…"}
          </button>
        )}
      </div>
      {saved && <p role="status">Saved as “{saved}”.</p>}
      <Problem>{problem ?? result?.problem}</Problem>
      {sure && (
        <Confirm title={`Finish this job and free ${job.hostName}?`} yes="Finish" close={() => setSure(false)} confirm={() => act({ do: "finishJob", id: job.id })}>
          This job's data is deleted from the host, so Try it won't work after this. The adapter on this Mac stays.
        </Confirm>
      )}
    </Panel>
  );
}

function TryIt({ chat }: { chat: ChatView }) {
  const [text, setText] = useState("");
  const end = useRef<HTMLDivElement>(null);
  const waiting = chat.exchanges.some((e) => !e.problem && (e.base == null || e.finetuned == null));
  const answers = chat.exchanges.map((e) => `${e.base?.length}/${e.finetuned?.length}`).join();
  useEffect(() => {
    end.current?.scrollIntoView({ block: "end" }); // may return a promise: not for React
  }, [answers]);
  const send = () => {
    if (!text.trim() || waiting) return;
    void act({ do: "askBoth", text: text.trim() });
    setText("");
  };
  return (
    <section className="panel chat" aria-label="Try it">
      <div className="row">
        <h2>Try it</h2>
        <button type="button" onClick={() => act({ do: "closeChat" })}>
          Back to the curve
        </button>
      </div>
      <div className="said" role="log" tabIndex={0} aria-label="Answers">
        {chat.exchanges.length === 0 && <p className="cap">Ask something, and see what the model said before and after your fine-tune.</p>}
        {chat.exchanges.map((e) => (
          <div className="stack" key={e.id}>
            <p className="asked">{e.prompt}</p>
            {e.problem ? <Problem>{e.problem}</Problem> : <Pair base={e.base} finetuned={e.finetuned} />}
          </div>
        ))}
        <div ref={end} />
      </div>
      <Problem>{chat.problem}</Problem>
      <form
        className="ask"
        onSubmit={(e) => {
          e.preventDefault();
          send();
        }}
      >
        <input autoFocus aria-label="Ask both models" placeholder="Ask both models…" value={text} disabled={!chat.running} onChange={(e) => setText(e.target.value)} />
        <button type="submit" className="primary" disabled={!chat.running || waiting || !text.trim()}>
          Send
        </button>
      </form>
    </section>
  );
}

function Pair({ base, finetuned }: { base: string | null; finetuned: string | null }) {
  const said = (text: string | null) => (text == null ? <p className="cap">Thinking…</p> : <ModelText text={text} />);
  return (
    <div className="pair">
      <div>
        <h3 className="cap">Original</h3>
        {said(base)}
      </div>
      <div>
        <h3 className="cap yellow">Fine-tuned</h3>
        {said(finetuned)}
      </div>
    </div>
  );
}

function Answers({ answers }: { answers: Compare[] }) {
  return (
    <Panel title="Before and after">
      {answers.map((a, i) => (
        <div className="stack" key={i}>
          <p className="asked">{a.prompt}</p>
          <Pair base={a.base} finetuned={a.finetuned} />
        </div>
      ))}
    </Panel>
  );
}

function Details({ job }: { job: JobView }) {
  const { settings } = job;
  return (
    <Panel title="Details">
      <Readings>
        {job.done && <Settings settings={settings} />}
        <Reading name="Checkpoints" value={job.checkpoints.join(", ") || "–"} />
        <Reading name="Session" value={job.sessionId ?? "–"} />
        {job.download && <Reading name="Adapter download" value={job.download} />}
      </Readings>
      <Log name="job" again={job.step} />
    </Panel>
  );
}

/** The end of a log, read when it's opened and again as the job goes on. */
export function Log({ name, again }: { name: "job" | "engine"; again: number }) {
  const [open, setOpen] = useState(false);
  const [text, setText] = useState("");
  useEffect(() => {
    if (open) logTail(name).then(setText, (why) => setText(String(why)));
  }, [open, name, again]);
  return (
    <details onToggle={(e) => setOpen(e.currentTarget.open)}>
      <summary>Log</summary>
      <pre tabIndex={0}>{text || "(nothing yet)"}</pre>
    </details>
  );
}
