import { type ReactNode, useState } from "react";
import { act } from "../api";
import type { HostView, NetworkView, PersonView, ShareView, WaitingView } from "../core";
import { gb, lastSeen, shortId } from "../format";
import { Icon } from "../icons";
import { Confirm, Dialog, Menu, Note, Problem, useNow, useProblem } from "../ui";
import { AddMac, Joining } from "./Connect";
import { InviteDialog, InviteLink, type InviteStep } from "./Invite";

type Props = { network: NetworkView; hosts: HostView[]; share: ShareView; advanced: boolean };
type Attempt = (action: Promise<void>) => void;

export function Network({ network, hosts, share, advanced }: Props) {
  const { people, waiting, isMain, joining, problem: unreachable } = network;
  const [inviting, setInviting] = useState<InviteStep | null>(null);
  const alone = !people.length && !waiting.length;
  return (
    <div className="network">
      {unreachable && <Note>{unreachable}</Note>}
      {joining ? (
        <Joining asked={joining} />
      ) : (
        <>
          {!alone && <People network={network} hosts={hosts} advanced={advanced} invite={() => setInviting("link")} />}
          {alone && isMain && (
            <section className="hello">
              <h2>Train on your friends' Macs</h2>
              <p className="soft">Send this link to people you know. Once they press it, you can use each other's Macs while they're idle.</p>
              <InviteLink network={network} open={setInviting} />
            </section>
          )}
          {alone && !isMain && (
            <section className="hello">
              <h2>Nobody is connected yet</h2>
              <p className="soft">Invite people on your main Mac, and this one follows.</p>
            </section>
          )}
          <YourMacs network={network} hosts={hosts} share={share} advanced={advanced} />
          <WhoSees />
        </>
      )}
      {inviting && <InviteDialog network={network} first={inviting} close={() => setInviting(null)} />}
      {isMain && network.adding && <AddMac link={network.adding.link} />}
    </div>
  );
}

function People({ network, hosts, advanced, invite }: { network: NetworkView; hosts: HostView[]; advanced: boolean; invite: () => void }) {
  const { people, waiting, idle, isMain } = network;
  const [leaving, setLeaving] = useState<PersonView | null>(null);
  const [problem, attempt] = useProblem();
  return (
    <section className="stack" aria-label="People">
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
        {isMain && (
          <button type="button" className="primary" onClick={invite}>
            Invite people
          </button>
        )}
      </div>
      <Problem>{problem}</Problem>
      <ul className="people">
        {people.map((person) => (
          <Row key={person.person} name={person.name} menu={isMain && <Menu name={person.name} items={[["Disconnect…", () => setLeaving(person)]]} />}>
            {hosts
              .filter((host) => person.macs.includes(host.id))
              .map((host) => (
                <Mac key={host.id} host={host} advanced={advanced} />
              ))}
          </Row>
        ))}
        {waiting.map((asked) => (
          <Waiting key={asked.person} asked={asked} attempt={attempt} />
        ))}
      </ul>
      {leaving && <Leave person={leaving} attempt={attempt} close={() => setLeaving(null)} />}
    </section>
  );
}

/** Somebody, or a Mac of the user's. */
function Row({ name, icon, menu, children }: { name: string; icon?: ReactNode; menu?: ReactNode; children: ReactNode }) {
  return (
    <li>
      <span className="face" aria-hidden="true">
        {icon ?? [...name][0]}
      </span>
      <div className="who">
        <h3>{name}</h3>
        {children}
      </div>
      {menu}
    </li>
  );
}

function Mac({ host, advanced }: { host: HostView; advanced: boolean }) {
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
      {advanced && <Details host={host} />}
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
      <p className={problem ? "warn" : "dim"}>{problem ?? "You're connected as soon as both your Macs are on."}</p>
    </Row>
  );
}

export function Leave({ person: { person, name, yourRun }, attempt, close }: { person: PersonView; attempt: Attempt; close: () => void }) {
  return (
    <Dialog title={`Disconnect from ${name}?`} close={close}>
      <p className="soft">You can't use each other's Macs any more, and the links you've sent stop working for {name}. To connect again, send a new one.</p>
      {yourRun && (
        <p className="problem">
          Your run “{yourRun}” is on {name}'s Mac and ends.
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

function YourMacs({ network: { isMain, myMacs }, hosts, share, advanced }: Props) {
  const [removing, setRemoving] = useState<{ person: string; mac: string } | "this" | null>(null);
  const [problem, attempt] = useProblem();
  const others = myMacs.flatMap(({ host: id, person }) => {
    const host = hosts.find((h) => h.id === id);
    return host ? [{ host, person }] : [];
  });
  const takeOut = !isMain && <Menu name="This Mac" items={[["Take this Mac out…", () => setRemoving("this")]]} />;
  return (
    <section className="stack" aria-label="Your Macs">
      <div className="row">
        <h2>Your Macs</h2>
        {isMain && (
          <button type="button" className="plain-link" onClick={() => attempt(act({ do: "addMac" }))}>
            Add another Mac…
          </button>
        )}
      </div>
      <Problem>{problem}</Problem>
      <ul className="people">
        <Row name="This Mac" icon={<Icon name="mac" />} menu={takeOut}>
          <div className="mac-line">
            <span>{share.chip && `${share.chip}, ${gb(Math.round(share.memoryGb))}`}</span>
            <State tone={share.on ? "good" : "off"}>{share.on ? "Shared" : "Not shared"}</State>
          </div>
          {!isMain && <p className="dim">It follows your main Mac. People are invited there, and Macs added or removed.</p>}
          {isMain && others.length > 0 && <p className="dim">Your main Mac: people are invited here, and Macs added.</p>}
        </Row>
        {others.map(({ host, person }) => (
          <Row key={host.id} name={host.mac} icon={<Icon name="mac" />} menu={person && <Menu name={host.mac} items={[["Remove…", () => setRemoving({ person, mac: host.mac })]]} />}>
            <Mac host={{ ...host, mac: "" }} advanced={advanced} />
          </Row>
        ))}
      </ul>
      {removing && (
        <Confirm
          title={removing === "this" ? "Take this Mac out?" : `Remove ${removing.mac}?`}
          yes={removing === "this" ? "Take it out" : "Remove"}
          close={() => setRemoving(null)}
          confirm={() => attempt(act(removing === "this" ? { do: "leaveMain" } : { do: "removeMac", person: removing.person }))}
        >
          {removing === "this" ? "This Mac" : "That Mac"} can't use your connections' Macs any more, and they can't use it. Runs between them end. Your connections stay on your main Mac.
        </Confirm>
      )}
    </section>
  );
}

function WhoSees() {
  return (
    <div className="who-sees">
      <p>The owner of a Mac that works on your run could read your examples.</p>
      <details>
        <summary>What else people you're connected with can see</summary>
        <p>Your examples are encrypted on the way and never saved on the other Mac. That makes them hard to read, but it has to open them to train.</p>
        <p>They can't run programs on your Mac or see your files. Your Macs and theirs learn each other's internet address.</p>
      </details>
    </div>
  );
}
