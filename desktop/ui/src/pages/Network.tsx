import { type ReactNode, useState } from "react";
import { act } from "../api";
import type { HostView, NetworkView, PersonView, WaitingView } from "../core";
import { gb, lastSeen, shortId } from "../format";
import { Icon } from "../icons";
import { Dialog, Menu, Note, Problem, useNow, useProblem } from "../ui";
import { InviteDialog, InviteLink, type InviteStep } from "./Invite";

type Attempt = (action: Promise<void>) => void;

export function Network({ network, hosts }: { network: NetworkView; hosts: HostView[] }) {
  const { people, waiting, problem: unreachable } = network;
  const [inviting, setInviting] = useState<InviteStep | null>(null);
  return (
    <div className="network">
      {unreachable && <Note>{unreachable}</Note>}
      {people.length + waiting.length > 0 ? (
        <People network={network} hosts={hosts} invite={() => setInviting("link")} />
      ) : (
        <section className="hello">
          <h2>Train on your friends' Macs</h2>
          <p className="soft">Send this link to people you know. Once they press it, you can use each other's Macs while they're idle.</p>
          <InviteLink network={network} open={setInviting} />
        </section>
      )}
      <WhoSees />
      {inviting && <InviteDialog network={network} first={inviting} close={() => setInviting(null)} />}
    </div>
  );
}

function People({ network, hosts, invite }: { network: NetworkView; hosts: HostView[]; invite: () => void }) {
  const { people, waiting, idle } = network;
  const [leaving, setLeaving] = useState<PersonView | null>(null);
  const [problem, attempt] = useProblem();
  return (
    <section className="stack" aria-label="Connections">
      <div className="row">
        <p className="soft" role="status">
          {idle > 0 ? (
            <>
              <b className="yellow">
                {idle} {idle === 1 ? "Mac" : "Macs"} idle
              </b>{" "}
              for your runs right now
            </>
          ) : (
            "No Mac is idle right now"
          )}
        </p>
        <button type="button" className="primary" onClick={invite}>
          Invite people
        </button>
      </div>
      <Problem>{problem}</Problem>
      <ul className="people">
        {people.map((person) => {
          const host = hosts.find(({ id }) => id === person.mac);
          return (
            <Row key={person.person} name={person.name} menu={<Menu name={person.name} items={[["Disconnect…", () => setLeaving(person)]]} />}>
              {host && <Mac host={host} />}
            </Row>
          );
        })}
        {waiting.map((asked) => (
          <Waiting key={asked.person} asked={asked} attempt={attempt} />
        ))}
      </ul>
      {leaving && <Leave person={leaving} attempt={attempt} close={() => setLeaving(null)} />}
    </section>
  );
}

/** One Mac: whoever has two is there twice. */
function Row({ name, menu, children }: { name: string; menu: ReactNode; children: ReactNode }) {
  return (
    <li>
      <span className="face" aria-hidden="true">
        <Icon name="mac" />
      </span>
      <div className="who">
        <h3>{name}</h3>
        {children}
      </div>
      {menu}
    </li>
  );
}

function Mac({ host }: { host: HostView }) {
  const { mac, specs, seen, status, tone, heldBy, yours } = host;
  const now = useNow(false);
  return (
    <div className="mac-line">
      <span>{mac}</span>
      <State tone={specs ? tone : "off"}>
        {status}
        {yours && !heldBy && " · your run"}
        {seen != null && ` · last seen ${lastSeen(seen, now)}`}
      </State>
      {heldBy && (
        <button type="button" className="plain-link" onClick={() => act({ do: "openJob", id: heldBy })}>
          Open job
        </button>
      )}
      <Details host={host} />
    </div>
  );
}

/** Always in words: the dot only helps to find it. */
const State = ({ tone, children }: { tone: string; children: ReactNode }) => <span className={`state ${tone}`}>{children}</span>;

function Details({ host: { path, specs, endpointId } }: { host: HostView }) {
  const how = path && `${path.relay ? "Through a relay, which is slower" : "Direct"}${path.rttMs == null ? "" : ` · ${Math.round(path.rttMs)} ms`}`;
  const all = [how, specs && `models up to ${gb(specs.maxModelGb)}`, specs && `macOS ${specs.macos}`, specs?.engine, endpointId && `endpoint ${shortId(endpointId)}`];
  return <span className="cap details">{all.filter(Boolean).join(" · ")}</span>;
}

/** I pressed their link, and they haven't heard of it yet, or it was no good. */
function Waiting({ asked: { person, name, problem }, attempt }: { asked: WaitingView; attempt: Attempt }) {
  const stop = () => attempt(act({ do: "stopWaiting", person }));
  const remove = (
    <button type="button" className="quiet" aria-label={`Remove ${name}`} onClick={stop}>
      Remove
    </button>
  );
  return (
    <Row name={name} menu={problem ? remove : <Menu name={name} items={[["Stop connecting", stop]]} />}>
      <p className={problem ? "warn" : "dim"}>{problem ?? "You're connected as soon as both Macs are on."}</p>
    </Row>
  );
}

export function Leave({ person: { person, name, yourRun }, attempt, close }: { person: PersonView; attempt: Attempt; close: () => void }) {
  return (
    <Dialog title={`Disconnect from ${name}?`} close={close}>
      <p className="soft">You can't use each other's Macs any more, and the links you've sent stop working for {name}. To connect again, send a new one.</p>
      {yourRun && (
        <p className="problem">
          Your run “{yourRun}” is on {name} and ends.
        </p>
      )}
      <div className="buttons end">
        <button type="button" onClick={close}>
          Cancel
        </button>
        <button
          type="button"
          className="danger"
          onClick={() => {
            close();
            attempt(act({ do: "disconnect", person }));
          }}
        >
          Disconnect
        </button>
      </div>
    </Dialog>
  );
}

function WhoSees() {
  return (
    <div className="who-sees">
      <p>The owner of a Mac that works on your run could read your examples.</p>
      <details>
        <summary>What else people you're connected with can see</summary>
        <p>Your examples are encrypted on the way and never saved on the other Mac. That makes them hard to read, but it has to open them to train.</p>
        <p>They can't run programs on your Mac or see your files. Your Mac and theirs learn each other's internet address.</p>
      </details>
    </div>
  );
}
