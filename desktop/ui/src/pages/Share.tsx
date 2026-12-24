import { useEffect, useRef, useState } from "react";
import { act, copyCode } from "../api";
import type { AppView, FriendsJobView, SelfTestView, ShareView } from "../core";
import { ago, date, gb, loss, shortId } from "../format";
import { Confirm, Note, Panel, Problem, Stat, Switch, useNow, useProblem } from "../ui";
import { Log } from "./Job";

export function Share({ share, selfTest, app }: { share: ShareView; selfTest: SelfTestView; app: AppView }) {
  const { advanced, findsMacs } = app;
  return (
    <div className="grid">
      <div className="stack wide">
        <section className="panel banner" aria-label="Sharing">
          <div className="row">
            <div role="status">
              <p className={`big ${share.tone}`}>{share.title}</p>
              <p className="soft">{share.detail}</p>
            </div>
            <Switch label="Share this Mac" on={share.on} change={(on) => act({ do: "setSharing", on, sure: false })} />
          </div>
        </section>
        {share.notice && <Note>{share.notice}</Note>}
        {share.lidNotice && (
          <Note action={<button type="button" onClick={() => act({ do: "dismissLidNotice" })}>Got it</button>}>
            Keep the lid open, or use an external display. Closing the lid puts this Mac to sleep and stops a job.
          </Note>
        )}
        {share.job && <FriendsJob job={share.job} advanced={advanced} />}
        {findsMacs && (
          <Panel title="Who can use this Mac">
            <p className="soft">
              While it's shared, anyone who uses PostLab can find this Mac and send it a fine-tune job, one at a time. A job can't run programs or see your files.
            </p>
            {app.listProblem ? <Note>{app.listProblem}</Note> : share.reach && <Reach reach={share.reach} />}
          </Panel>
        )}
        {(advanced || !findsMacs) && <Connect share={share} advanced={advanced} showReach={!findsMacs} />}
        {advanced && (
          <Panel>
            <Log name="engine" again={share.job?.step ?? 0} />
          </Panel>
        )}
      </div>
      <Limits share={share} selfTest={selfTest} advanced={advanced} />
    </div>
  );
}

function FriendsJob({ job, advanced }: { job: FriendsJobView; advanced: boolean }) {
  const [sure, setSure] = useState(false);
  const now = useNow(true);
  return (
    <Panel title="Current job">
      <dl className="stack">
        <Stat name="Model" value={job.model} />
        <Stat name="Steps done" value={job.step} />
        <Stat name={job.step === 0 ? "Started" : "Last step"} value={ago(job.lastActivity, now)} />
        <Stat name="Memory in use" value={gb(job.memoryGb)} />
        {advanced && job.loss != null && <Stat name="Loss" value={loss(job.loss)} />}
        {advanced && <Stat name="Session" value={job.sessionId} />}
      </dl>
      {!job.trained && (
        <p className="cap">
          No new steps for a while? The job is probably done, and your friend still needs to finish it in PostLab. If they don't, this Mac is freed after 30 minutes.
        </p>
      )}
      <div className="buttons">
        <button type="button" className="danger" onClick={() => setSure(true)}>
          Stop job…
        </button>
      </div>
      {sure && (
        <Confirm title="Stop your friend's job?" yes="Stop job" close={() => setSure(false)} confirm={() => act({ do: "stopFriendsJob" })}>
          They'll see that you stopped it. This Mac stays shared and can take another job.
        </Confirm>
      )}
    </Panel>
  );
}

const Reach = ({ reach }: { reach: NonNullable<ShareView["reach"]> }) => (
  <p role="status" className={reach.tone}>
    {reach.text}
  </p>
);

function Connect({ share, advanced, showReach }: { share: ShareView; advanced: boolean; showReach: boolean }) {
  const [copied, setCopied] = useState(false);
  const [sure, setSure] = useState(false);
  const [problem, attempt] = useProblem();
  useEffect(() => {
    if (!copied) return;
    const timer = setTimeout(() => setCopied(false), 2000);
    return () => clearTimeout(timer);
  }, [copied]);
  return (
    <Panel title="Pairing code">
      <p className="soft">For Python scripts, and for pairing by hand. The link is encrypted. If it can't be direct, it passes through a relay that can't read it.</p>
      <div className="buttons">
        <button type="button" className="primary" disabled={!share.hasCode} onClick={async () => setCopied((await attempt(copyCode().then(() => true))) ?? false)}>
          {copied ? "Copied" : "Copy pairing code"}
        </button>
        <button type="button" disabled={!share.hasCode} onClick={() => setSure(true)}>
          New key…
        </button>
        {showReach && share.reach && <Reach reach={share.reach} />}
      </div>
      <span className="unseen" role="status">
        {copied && "Pairing code copied"}
      </span>
      <Problem>{problem}</Problem>
      <p className="cap">
        {share.hasCode
          ? "It works on any network until you make a new key. Send it privately, like a password. On the other Mac it's pasted in PostLab → Hosts → Add host."
          : share.on
            ? "Starting…"
            : "Turn on sharing to get a code."}
      </p>
      {advanced && share.endpointId && (
        <p className="cap">
          Endpoint {shortId(share.endpointId)}
          {share.relay && ` · home relay ${share.relay}`}
        </p>
      )}
      {sure && (
        <Confirm title="Make a new key?" yes="Make a new key" close={() => setSure(false)} confirm={() => act({ do: "newKey" })}>
          Codes you've already sent stop working. Macs that found this one by themselves get the new key by themselves.
          {share.job && " The job running now ends."}
        </Confirm>
      )}
    </Panel>
  );
}

function Limits({ share, selfTest, advanced }: { share: ShareView; selfTest: SelfTestView; advanced: boolean }) {
  const { last } = selfTest;
  const [problem, attempt] = useProblem();
  const set = (memoryCapPercent: number, onlyOnPower: boolean) => void act({ do: "setLimits", memoryCapPercent, onlyOnPower });
  const power = share.onBattery ? "On battery" : "On power adapter";
  return (
    <Panel title="Limits">
      <div className="row">
        <span>Only on power adapter</span>
        <Switch label="Only on power adapter" on={share.onlyOnPower} change={(on) => set(share.memoryCapPercent, on)} />
      </div>
      <p className="cap">
        {share.onlyOnPower
          ? "Unplugging this Mac pauses its job until it's plugged in again."
          : "On battery, a job pauses at 30% and jobs start again from 40%."}
      </p>
      {share.openAtLogin != null && (
        <>
          <div className="row">
            <span>Open at login</span>
            <Switch label="Open at login" on={share.openAtLogin} change={(on) => attempt(act({ do: "setOpenAtLogin", on }))} />
          </div>
          <p className="cap">In the menu bar, without a window. Sharing stays as you left it.</p>
          <Problem>{problem}</Problem>
        </>
      )}
      {advanced && <Memory share={share} save={(percent) => set(percent, share.onlyOnPower)} />}
      {share.settingsPending && <Note>The new limits start when this job ends.</Note>}
      <hr />
      <h2>This Mac</h2>
      <dl className="stack">
        <Stat name="Chip" value={share.chip} />
        <Stat name="Memory" value={gb(Math.round(share.memoryGb))} />
        <Stat name="Power" value={share.batteryPercent == null ? power : `${power}, ${share.batteryPercent}%`} tone={share.onBattery ? "warn" : "plain"} />
        <Stat name="Self-test" value={last ? `${last.passed ? "Passed" : "Failed"} ${date(last.at)}` : "Not run yet"} tone={last && !last.passed ? "bad" : "plain"} />
      </dl>
      <button type="button" onClick={() => act({ do: "showPage", page: "selfTest" })}>
        {last ? "Open Self-test" : "Run Self-test…"}
      </button>
    </Panel>
  );
}

/** Saved once the slider rests: a new limit restarts the engine. */
function Memory({ share, save }: { share: ShareView; save: (percent: number) => void }) {
  const [percent, setPercent] = useState(share.memoryCapPercent);
  const newest = useRef(save);
  newest.current = save;
  useEffect(() => setPercent(share.memoryCapPercent), [share.memoryCapPercent]);
  useEffect(() => {
    if (percent === share.memoryCapPercent) return;
    const timer = setTimeout(() => newest.current(percent), 800);
    return () => clearTimeout(timer);
  }, [percent, share.memoryCapPercent]);
  return (
    <>
      <label className="field">
        <span>Memory for jobs: {percent}%</span>
        <input type="range" min={25} max={90} step={5} value={percent} onChange={(e) => setPercent(Number(e.target.value))} />
      </label>
      <p className="cap">
        Up to {gb((share.memoryGb * percent) / 100)} of this Mac's {gb(Math.round(share.memoryGb))}. Bigger models are refused.
      </p>
    </>
  );
}
