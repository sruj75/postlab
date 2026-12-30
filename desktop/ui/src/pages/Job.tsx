import { useEffect, useRef, useState } from "react";
import { act, logTail, saveAdapter, showJob } from "../api";
import type { ChatView, Compare, HostView, JobSettings, JobView } from "../core";
import { Curve } from "../Curve";
import { Dial } from "../Dial";
import { clock, dateTime, loss, rate, roughly } from "../format";
import { HostCard } from "../HostCard";
import { ModelText } from "../ModelText";
import { Confirm, Note, Panel, Problem, Reading, Readings, useNow, useProblem } from "../ui";
import { Together } from "./Together";
import { LearnedFrom, WhoWrites } from "./Written";
import { AllNumbers, CurveTable, latest, SavedStates, WhereTheTimeWent } from "./Numbers";

type Props = { job: JobView; hosts: HostView[]; chat: ChatView | null; advanced: boolean };

export function JobPage({ job, hosts, chat, advanced }: Props) {
  const host = hosts.find((h) => h.id === job.hostId);
  return (
    <div className="grid job">
      {chat?.jobId === job.id ? <TryIt chat={chat} /> : <Hero job={job} advanced={advanced} />}
      <div className="stack wide">
        {job.done ? <Result job={job} trying={chat?.jobId === job.id} /> : <Telemetry job={job} advanced={advanced} />}
        {job.answers.length > 0 && <Answers answers={job.answers} />}
        {job.team && <Together team={job.team} advanced={advanced} />}
        {job.writing && <WhoWrites job={job} writing={job.writing} advanced={advanced} />}
        {job.learnsWith && <LearnedFrom key={job.id} job={job} learnsWith={job.learnsWith} />}
        {advanced ? (
          <>
            {job.isCode && job.step > 0 && <WhereTheTimeWent time={job.time} />}
            <AllNumbers job={job} />
            <SavedStates job={job} />
            <Details job={job} />
          </>
        ) : (
          <CurveTable job={job} />
        )}
      </div>
      {job.hostName ? (
        <HostCard name={job.hostName} host={host} advanced={advanced} />
      ) : (
        <section className="panel stack" aria-label="Host: none">
          <h2>{job.running ? "No Mac yet" : "No Mac"}</h2>
          <p className="cap">{job.status === "Waiting for a Mac" ? "It takes the first one that's free." : job.running ? "PostLab picks one once this run is ready to train." : "This run ended before a Mac took it."}</p>
        </section>
      )}
      <Dial step={job.step} total={job.totalSteps ?? job.settings.steps} running={job.running} />
    </div>
  );
}

function Hero({ job, advanced }: { job: JobView; advanced: boolean }) {
  const now = useNow(job.running);
  const seconds = job.running ? (now - job.createdAt) / 1000 : job.seconds;
  const { rewards } = job;
  const { points, heldOut } = rewards ?? job;
  const [name, held] = rewards ? ["Reward", "Held-out reward"] : ["Loss", "Held-out loss"];
  const [first, last] = rewards ? [points[0]?.[1], points.at(-1)?.[1]] : [job.firstLoss, job.loss];
  return (
    <section className="panel hero" aria-label={name}>
      <Curve
        points={points}
        heldOut={heldOut}
        names={[name, held]}
        total={job.totalSteps ?? job.settings.steps}
        checkpoints={advanced ? job.checkpoints : []}
        resumedFrom={job.resumedFrom}
        cutAt={job.cutAt}
        moves={job.moves}
        left={214}
        top={76}
      />
      {heldOut.length > 0 && (
        <ul className="plain key legend">
          <li className="cap">
            <span className="swatch" /> {name}
          </li>
          <li className="cap">
            <span className="swatch held" /> {held}
          </li>
        </ul>
      )}
      <div className="side">
        <div>
          <span className="pill">{job.model}</span>
          {job.isCode && <p className="cap">4-bit version</p>}
        </div>
        <dl className="stack">
          <div>
            <dt className="cap">{job.running ? `${name} now` : `Last ${name.toLowerCase()}`}</dt>
            <dd className="big yellow">{last == null ? "–" : loss(last)}</dd>
          </div>
          <Reading name="Started at" value={first == null ? "–" : loss(first)} />
        </dl>
        {(rewards || !job.learnsWith) && <p className={`val ${job.trendTone}`}>{job.trend}</p>}
        <p className="cap">{whatItMeans(job, advanced)}</p>
      </div>
      <div className="corner">
        {job.running && (
          <button type="button" className="danger" disabled={job.cancelling} onClick={() => act({ do: "cancelJob", id: job.id })}>
            {job.isCode ? "Stop" : "Cancel"}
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

/** The curve, in words. */
function whatItMeans(job: JobView, advanced: boolean): string {
  if (job.rewards) return `Higher means better answers, by your own scoring.${job.rewards.heldOut.length ? " Held-out questions are never trained on." : ""}`;
  if (job.learnsWith) return "Learning from its own answers, the loss doesn't say how good they are. With postlab.log(reward=…) in your script, your reward is here instead.";
  return `${advanced ? "Mean loss per weighted token." : "Lower means fewer mistakes on your examples."}${job.heldOut.length ? " Held-out examples are never trained on." : ""}`;
}

function Telemetry({ job, advanced }: { job: JobView; advanced: boolean }) {
  const { settings } = job;
  // Only the script knows how many steps there will be. A recipe and the form say it.
  const known = job.totalSteps != null || !job.isCode;
  const left = job.running && job.secondsLeft != null ? `about ${roughly(job.secondsLeft)}` : "–";
  return (
    <Panel>
      {job.failure && (
        <div role="alert">
          <h2 className={job.tone}>It stopped: {job.failure.text}</h2>
          {advanced && <p className="cap">Error code: {job.failure.code}</p>}
        </div>
      )}
      {job.carryOn && <CarryOn id={job.id} text={job.carryOn.text} can={job.carryOn.can} />}
      <Readings>
        <Reading name="Progress" value={job.progress} />
        {known && job.running && <Reading name="Time left" value={left} />}
        {known && <Reading name="Examples" value={job.examples ?? "–"} />}
        {job.dataset && <Reading name="Dataset" value={job.dataset} />}
        {!known && (job.rewards ? <Reading name="Reward" value={latest(job, "reward")} /> : <Reading name="Loss" value={latest(job, "loss")} />)}
        {advanced && (
          <>
            <Reading name="Speed" value={job.tokensPerSecond == null ? "–" : `${Math.round(job.tokensPerSecond)} tok/s`} />
            <Reading name="Time per step" value={`${latest(job, "secondsPerStep")} s`} />
            {job.isCode ? (
              <>
                <Reading name="Learning rate" value={latest(job, "lr")} />
                <Reading name="Examples per step" value={latest(job, "examples")} />
              </>
            ) : (
              <Settings settings={settings} />
            )}
          </>
        )}
      </Readings>
      {job.downloaded != null && <progress value={job.downloaded} aria-label="Adapter download" />}
      {job.notes.map((note) => (
        <Note
          key={note}
          action={
            job.asksForThisMac && (
              <button type="button" className="primary" onClick={() => act({ do: "useThisMac", id: job.id })}>
                Use this Mac too
              </button>
            )
          }
        >
          {note}
        </Note>
      ))}
      <hr />
      <div className="row">
        <p className="cap">
          {job.running ? whatItNeeds(job) : `Started ${dateTime(job.createdAt)}`}
        </p>
        {!job.running && (
          <button type="button" onClick={() => act({ do: "showPage", page: "start" })}>
            Start training
          </button>
        )}
      </div>
    </Panel>
  );
}

/** What has to stay open. A recipe trains in a process of its own; a script is the user's. */
function whatItNeeds(job: JobView): string {
  if (job.recipeRun)
    return "This run needs this Mac: your data and the training loop stay here. You can close this window and the terminal, but keep PostLab open. If this Mac sleeps, the run carries on after.";
  return `You can close this window. Training carries on while PostLab ${job.isCode ? "and your script are" : "is"} open.`;
}

/** What happens to a recipe's run that was cut off or stopped. A script's own run is the script's. */
function CarryOn({ id, text, can }: { id: string; text: string; can: boolean }) {
  const [starting, setStarting] = useState(false);
  const [problem, attempt] = useProblem();
  const go = async () => {
    setStarting(true);
    await attempt(act({ do: "continueJob", id }));
    setStarting(false);
  };
  return (
    <>
      <Note
        action={
          can && (
            <button type="button" className="primary" disabled={starting} onClick={go}>
              {starting ? "Continuing…" : "Continue"}
            </button>
          )
        }
      >
        {text}
      </Note>
      <Problem>{problem}</Problem>
    </>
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
  const checks = job.rewards ? job.rewards.heldOut : job.heldOut;
  const [before, after] = [checks[0], checks.at(-1)];
  const heldOut = before && after && before !== after;
  const better = heldOut && (job.rewards ? after[1] > before[1] : after[1] < before[1]);
  const change = heldOut
    ? `: held-out ${job.rewards ? "reward" : "loss"} ${loss(before[1])} → ${loss(after[1])}`
    : job.learnsWith
      ? ""
      : job.firstLoss != null && job.loss != null
      ? `: loss ${loss(job.firstLoss)} → ${loss(job.loss)}`
      : "";
  const kept = !job.isCode || job.hasAdapter;
  const ready = result?.reachable && !result.finishing;
  return (
    <Panel title={`${kept ? "Your model is ready" : "The run is over"}${change}`}>
      {heldOut && <p className="soft">Held-out {job.rewards ? "questions" : "examples"} are ones it never saw while training, so {better ? "it really learned something." : "it didn't learn anything that helps with new ones."}</p>}
      {!kept && <p className="soft">The script saved no weights to try, so there's no model here.</p>}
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
        {job.isCode ? (
          <>
            {job.recipeRun && <Reading name="Run" value={job.recipeRun} />}
            <Reading name="LoRA rank" value={settings.rank ?? "–"} />
            <Reading name="Seed" value={job.seed ?? "–"} />
          </>
        ) : (
          job.done && <Settings settings={settings} />
        )}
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
