// What Advanced adds to a job's page: every number it has, where the time went, what it saved.
import { useState } from "react";
import type { JobView, TimeView } from "../core";
import { Spark } from "../Curve";
import { dateTime, loss, rate } from "../format";
import { AsTable, CopyButton, Panel, Table } from "../ui";

const GROUPS = ["Learning", "Answers", "Data", "Speed", "Your script's own"] as const;
type Group = (typeof GROUPS)[number];
type Kind = { title: string; about: string; group: Group; show: (value: number) => string };
const whole = (value: number) => String(Math.round(value));
const percent = (value: number) => `${whole(100 * value)}%`;
const KINDS: Record<string, Kind> = {
  reward: { title: "Reward", about: "of a step's answers, on average", group: "Learning", show: loss },
  "eval/reward": { title: "Held-out reward", about: "on questions it never trains on", group: "Learning", show: loss },
  loss: { title: "Loss", about: "per trained token", group: "Learning", show: loss },
  heldOut: { title: "Held-out loss", about: "on examples it never trains on", group: "Learning", show: loss },
  "eval/better": { title: "Better answer likelier", about: "of the held-back pairs", group: "Learning", show: percent },
  "eval/gained": { title: "Better answer gained", about: "of the held-back pairs, since the start", group: "Learning", show: percent },
  lr: { title: "Learning rate", about: "how big each change is", group: "Learning", show: (v) => rate(Number(v.toPrecision(3))) },
  answers: { title: "Answers", about: "written per step", group: "Answers", show: whole },
  answerLength: { title: "Length", about: "tokens per answer", group: "Answers", show: whole },
  endedThemselves: { title: "Ended by themselves", about: "the others got too long", group: "Answers", show: percent },
  writtenPerSecond: { title: "Tokens written per second", about: "by all Macs together", group: "Speed", show: whole },
  tokens: { title: "Tokens", about: "per step", group: "Data", show: whole },
  examples: { title: "Examples", about: "per step", group: "Data", show: whole },
  secondsPerStep: { title: "Time per step", about: "in seconds", group: "Speed", show: loss },
  tokensPerSecond: { title: "Tokens per second", about: "while the Mac computes", group: "Speed", show: whole },
};
/** Any number a script reports looks like the others. */
const kindOf = (name: string): Kind => KINDS[name] ?? { title: name, about: "from your script", group: "Your script's own", show: (v) => String(Number(v.toPrecision(4))) };

const allOf = (job: JobView) => (job.heldOut.length ? [...job.numbers, { name: "heldOut", points: job.heldOut }] : job.numbers).map(({ name, points }) => ({ ...kindOf(name), name, points }));
/** The latest, as words, or a dash. */
export function latest(job: JobView, name: string) {
  const value = job.numbers.find((n) => n.name === name)?.points.at(-1)?.[1];
  return value === undefined ? "–" : kindOf(name).show(value);
}

export function AllNumbers({ job }: { job: JobView }) {
  const [table, setTable] = useState(false);
  const [find, setFind] = useState("");
  const all = allOf(job);
  if (!all.length) return null;
  const found = all.filter((n) => n.title.toLowerCase().includes(find.trim().toLowerCase()));
  const groups = GROUPS.map((group) => ({ group, some: found.filter((n) => n.group === group) })).filter(({ some }) => some.length);
  return (
    <Panel title="All numbers">
      <div className="buttons">
        <input type="search" aria-label="Find a number" placeholder="Find a number" value={find} onChange={(e) => setFind(e.target.value)} />
        <button type="button" onClick={() => setTable(!table)}>
          {table ? "Show as charts" : "Show as a table"}
        </button>
      </div>
      {!found.length && <p className="cap">No number with that name.</p>}
      {found.length > 0 && table && <Table name="All numbers" head={["Step", ...found.map((n) => n.title)]} rows={() => byStep(found)} />}
      {!table &&
        groups.map(({ group, some }) => (
          <div className="stack" key={group}>
            <h3 className="cap">{group}</h3>
            <dl className="minis">
              {some.map((n) => (
                <div key={n.name}>
                  <dt>
                    {n.title} <span className="cap">{n.about}</span>
                  </dt>
                  <dd className="val">{n.show(n.points[n.points.length - 1][1])}</dd>
                  <Spark values={n.points.map(([, value]) => value)} className={n.name === "heldOut" ? "held" : ""} />
                </div>
              ))}
            </dl>
          </div>
        ))}
    </Panel>
  );
}

/** A row for each step, the newest first. */
function byStep(numbers: { points: [number, number][]; show: Kind["show"] }[]) {
  const columns = numbers.map((n) => new Map(n.points));
  const steps = [...new Set(columns.flatMap((c) => [...c.keys()]))].sort((a, b) => b - a);
  return steps.map((step) => [
    step,
    ...columns.map((column, i) => {
      const value = column.get(step);
      return value === undefined ? "" : numbers[i].show(value);
    }),
  ]);
}

export function CurveTable({ job }: { job: JobView }) {
  const { rewards } = job;
  const main = rewards ? [{ name: "reward", points: rewards.points }, ...(rewards.heldOut.length ? [{ name: "eval/reward", points: rewards.heldOut }] : [])] : [{ name: "loss", points: job.points }];
  const lines = allOf({ ...job, heldOut: rewards ? [] : job.heldOut, numbers: main });
  return main[0].points.length ? <AsTable name="The curve as a table" head={["Step", ...lines.map((n) => n.title)]} rows={() => byStep(lines)} /> : null;
}

const PARTS = [
  { part: "writing", title: "Writing answers" },
  { part: "mac", title: "Training on the Mac" },
  { part: "sending", title: "Sending" },
  { part: "script", title: "Waiting for your script" },
] as const;

export function WhereTheTimeWent({ time }: { time: TimeView | null }) {
  if (!time)
    return (
      <Panel title="Where the time went">
        <p className="cap">That Mac's PostLab is too old to say how long it computes.</p>
      </Panel>
    );
  // Most runs learn from examples, and nothing is written.
  const parts = PARTS.filter(({ part }) => part !== "writing" || time.steps.some((s) => s.writing > 0));
  const [width, height] = [1000, 110];
  const longest = Math.max(...time.steps.map((s) => s.writing + s.mac + s.sending + s.script));
  const wide = width / Math.max(time.steps.length, 20);
  return (
    <Panel title="Where the time went">
      <p className="soft">{time.text}</p>
      <svg viewBox={`0 0 ${width} ${height}`} preserveAspectRatio="none" className="bars" role="img" aria-label={parts.map(({ part, title }) => `${title} ${time[part]} percent`).join(", ")}>
        {time.steps.map((s, i) => {
          let floor = height;
          return (
            <g key={s.step}>
              <title>{`Step ${s.step}: ${parts.map(({ part, title }) => `${title.toLowerCase()} ${loss(s[part])} s`).join(", ")}`}</title>
              {parts.map(({ part }) => {
                const tall = (height * s[part]) / longest;
                floor -= tall;
                // A gap between the parts, but never so big that one is gone.
                return <rect key={part} className={part} x={i * wide + 1} width={wide - 2} y={floor} height={Math.max(tall - 1.5, Math.min(tall, 0.5))} />;
              })}
            </g>
          );
        })}
      </svg>
      <ul className="plain key">
        {parts.map(({ part, title }) => (
          <li key={part} className="cap">
            <span className={`swatch ${part}`} />
            {title} <b>{time[part]}%</b>
          </li>
        ))}
      </ul>
      <p className="cap">
        The latest {time.steps.length === 1 ? "step" : `${time.steps.length} steps`}. The longest took {loss(longest)} s.
      </p>
      <AsTable name="As a table, in seconds" head={["Step", ...parts.map((p) => p.title)]} rows={() => [...time.steps].reverse().map((s) => [s.step, ...parts.map(({ part }) => loss(s[part]))])} />
    </Panel>
  );
}

export function SavedStates({ job }: { job: JobView }) {
  if (!job.saved.length) return null;
  const now = Date.now();
  return (
    <Panel title="Saved states">
      <Table
        name="Saved states"
        head={["Name", "Step", "Kept", "Path"]}
        rows={() =>
          job.saved.map((s) => [
            <>
              {s.name} {s.toAsk && <span className="cap">to ask, not to train on from</span>}
            </>,
            s.step,
            s.here ? "On this Mac" : s.keptUntil == null ? "–" : s.keptUntil < now ? "May be gone" : `Until ${dateTime(s.keptUntil)}, at least`,
            <CopyButton key={s.path} what={`of ${s.name}`} text={s.path}>
              Copy path
            </CopyButton>,
          ])
        }
      />
      <p className="cap">A script can go on from any of them, on any Mac once it's on this one. Until then it's on {job.hostName}.</p>
    </Panel>
  );
}
