import { type ReactNode, useEffect, useRef, useState } from "react";
import { act, copyInviteLink } from "../api";
import type { AskingView, HostView, InvitationView, NetworkView, PersonView, WaitingView } from "../core";
import { gb, lastSeen, left, shortId, since } from "../format";
import { CopyButton, Dialog, Note, Panel, Problem, useNow, useProblem } from "../ui";

type Props = { network: NetworkView; hosts: HostView[]; advanced: boolean };

export function Network({ network, hosts, advanced }: Props) {
  const { people, waiting, idle, isMain, joining, problem: unreachable } = network;
  const [leaving, setLeaving] = useState<PersonView | null>(null);
  const [problem, attempt] = useProblem();
  const mine = !joining && <YourMacs network={network} hosts={hosts} advanced={advanced} />;
  const invite = isMain && !joining && <Invite network={network} />;
  const adding = isMain && network.adding && <AddMac link={network.adding.link} />;
  if (joining || (!people.length && !waiting.length))
    return (
      <div className="lonely stack">
        {unreachable && <Note>{unreachable}</Note>}
        {joining && <Joining asked={joining} />}
        {invite}
        {!isMain && !joining && <p className="soft">You aren't connected with anyone yet. Invite people on your main Mac, and this one follows.</p>}
        {mine}
        {adding}
      </div>
    );
  return (
    <div className="grid">
      <div className="stack wide">
        {unreachable && <Note>{unreachable}</Note>}
        <Problem>{problem}</Problem>
        {people.length > 0 && (
          <p className="soft" role="status">
            {people.length} {people.length === 1 ? "connection" : "connections"} · {idle ? `${idle} idle ${idle === 1 ? "Mac" : "Macs"} for your runs right now` : "no idle Mac right now"}
          </p>
        )}
        <ul className="list" aria-label="People">
          {people.map((person) => (
            <Person key={person.person} person={person} hosts={hosts} advanced={advanced} leave={isMain ? () => setLeaving(person) : null} />
          ))}
          {waiting.map((asked) => (
            <Waiting key={asked.person} asked={asked} attempt={attempt} />
          ))}
        </ul>
      </div>
      <div className="stack wide">
        {invite}
        {mine}
        <Panel title="Good to know">
          <p className="soft">PostLab picks an idle Mac by itself, so there's nothing to choose here.</p>
          <p className="soft">
            <b>The owner of a Mac that works on your run could read your examples.</b> They're encrypted on the way and never saved there, which makes them hard to read, but that Mac has to open them to train.
          </p>
          <p className="soft">Connected people can't run programs on your Mac or see your files. Your Macs and theirs do learn each other's internet address.</p>
        </Panel>
        {adding}
      </div>
      {leaving && <Leave person={leaving} attempt={attempt} close={() => setLeaving(null)} />}
    </div>
  );
}

type Attempt = (action: Promise<void>) => void;

function Invite({ network: { name, invitations } }: { network: NetworkView }) {
  const [copied, setCopied] = useState(0);
  const [problem, attempt] = useProblem();
  return (
    <Panel title="Invite someone">
      <p className="soft">They press your link and you're connected. You can then use each other's Macs while they're idle.</p>
      <Name name={name} />
      <div className="buttons">
        <button type="button" className="primary" onClick={() => attempt(copyInviteLink().then(() => setCopied((n) => n + 1)))}>
          Copy invite link
        </button>
        <span className="soft" role="status" key={copied}>
          {copied > 0 && invitations.length > 0 && "Copied. Send it to one person."}
        </span>
      </div>
      <Problem>{problem}</Problem>
      {invitations.length > 0 && (
        <>
          <ul className="list" aria-label="Open links">
            {invitations.map((link) => (
              <OpenLink key={link.id} link={link} attempt={attempt} />
            ))}
          </ul>
          <p className="cap">Whoever presses a link first is connected, so send each one only to the person it's for.</p>
        </>
      )}
    </Panel>
  );
}

function OpenLink({ link: { id, link, made, until }, attempt }: { link: InvitationView; attempt: Attempt }) {
  const now = useNow(false);
  const from = since(made, now);
  return (
    <li className="mac">
      <div>Link from {from}</div>
      <p className="cap">For one person · {left(until, now)}</p>
      <div className="buttons flush">
        <CopyButton what={`the link from ${from} again`} text={link} className="quiet">
          Copy again
        </CopyButton>
        <button type="button" className="danger quiet" aria-label={`Cancel the link from ${from}`} onClick={() => attempt(act({ do: "cancelInvitation", id }))}>
          Cancel
        </button>
      </div>
    </li>
  );
}

/** Saved when it's done, not at every key: everybody connected is told. */
function Name({ name }: { name: string }) {
  const [text, setText] = useState<string | null>(null);
  const [problem, attempt] = useProblem();
  const change = useRef<HTMLButtonElement>(null);
  const was = useRef(false);
  useEffect(() => {
    if (was.current && text == null) change.current?.focus(); // the field it was in is gone
    was.current = text != null;
  }, [text]);
  if (text == null)
    return (
      <div>
        <p>
          They see you as <b>{name}</b>.
        </p>
        <div className="buttons flush">
          <button type="button" className="quiet" aria-label="Change your name" ref={change} onClick={() => setText(name)}>
            Change
          </button>
        </div>
      </div>
    );
  return (
    <form
      className="stack"
      onSubmit={async (e) => {
        e.preventDefault();
        if (await attempt(act({ do: "setName", name: text }).then(() => true))) setText(null);
      }}
      onKeyDown={(e) => e.key === "Escape" && setText(null)}
    >
      <label className="field">
        <span>Your name</span>
        <input autoFocus autoComplete="off" maxLength={40} value={text} onChange={(e) => setText(e.target.value)} />
      </label>
      <Problem>{problem}</Problem>
      <div className="buttons">
        <button type="submit" disabled={!text.trim()}>
          Save
        </button>
        <button type="button" onClick={() => setText(null)}>
          Cancel
        </button>
      </div>
    </form>
  );
}

function Person({ person, hosts, advanced, leave }: { person: PersonView; hosts: HostView[]; advanced: boolean; leave: (() => void) | null }) {
  const macs = hosts.filter((host) => person.macs.includes(host.id));
  return (
    <li className="panel stack">
      <div className="row">
        <h2>{person.name}</h2>
        {leave && (
          <button type="button" className="danger quiet" aria-label={`Disconnect from ${person.name}`} onClick={leave}>
            Disconnect…
          </button>
        )}
      </div>
      {macs.map((host) => (
        <Mac key={host.id} host={host} advanced={advanced} />
      ))}
    </li>
  );
}

function Mac({ host, advanced, children }: { host: HostView; advanced: boolean; children?: ReactNode }) {
  const { path, specs, seen, advice, heldBy, endpointId } = host;
  const now = useNow(false);
  const how = path && (path.relay ? "Slower: it goes through a relay" : "Direct") + (path.rttMs != null && (advanced || !path.relay) ? ` · ${Math.round(path.rttMs)} ms` : "");
  const more = [specs && `models up to ${gb(specs.maxModelGb)}`, specs && `macOS ${specs.macos}`, specs?.engine, endpointId && `endpoint ${shortId(endpointId)}`];
  return (
    <div className="row mac">
      <div>
        <div>{host.mac}</div>
        {how && <p className="cap">{how}</p>}
        {(seen != null || advice) && (
          <p className="cap">
            {seen != null && `Last seen ${lastSeen(seen, now)}. `}
            {advice}
          </p>
        )}
        {advanced && <p className="cap">{more.filter(Boolean).join(" · ")}</p>}
      </div>
      <div className="end">
        <b className={host.tone}>{host.status}</b>
        {heldBy ? (
          <p>
            <button type="button" className="quiet" onClick={() => act({ do: "openJob", id: heldBy })}>
              Open job
            </button>
          </p>
        ) : (
          host.yours && <p className="cap">Your run</p>
        )}
        {children}
      </div>
    </div>
  );
}

/** I pressed their link, and they haven't heard of it yet, or it was no good. */
function Waiting({ asked: { person, name, problem }, attempt }: { asked: WaitingView; attempt: Attempt }) {
  return (
    <li className="panel entry">
      <div className="open">
        <h2>{name}</h2>
        <p className="cap">{problem ?? "You're connected once both your Macs are on."}</p>
      </div>
      <b className={problem ? "warn" : "soft"}>{problem ? "Not connected" : "Offline"}</b>
      <button type="button" aria-label={problem ? `Remove ${name}` : `Cancel connecting with ${name}`} onClick={() => attempt(act({ do: "stopWaiting", person }))}>
        {problem ? "Remove" : "Cancel"}
      </button>
    </li>
  );
}

function Leave({ person, attempt, close }: { person: PersonView; attempt: Attempt; close: () => void }) {
  const { name, yourRun } = person;
  return (
    <Dialog title={`Disconnect from ${name}?`} close={close}>
      <p className="soft">Your Macs refuse {name} at once. If they work on a run of {name}'s, they stop it and delete its data. {name}'s Macs do the same with you.</p>
      {yourRun && (
        <p className="problem">
          Your run “{yourRun}” is on {name}'s Mac and ends.
        </p>
      )}
      <p className="soft">To connect again, one of you has to send a new link.</p>
      <div className="buttons end">
        <button type="button" autoFocus onClick={close}>
          Cancel
        </button>
        <button
          type="button"
          className="danger"
          onClick={() => {
            close();
            attempt(act({ do: "disconnect", person: person.person }));
          }}
        >
          Disconnect
        </button>
      </div>
    </Dialog>
  );
}

/** After somebody's link was opened. */
export function AskToConnect({ asking, network }: { asking: AskingView; network: NetworkView }) {
  const { name, addsMac, problem: bad } = asking;
  const [problem, attempt] = useProblem();
  const close = () => void act({ do: "closeLink" });
  if (bad)
    return (
      <Dialog title="This link can't be used" close={close}>
        <p className="soft">{bad}</p>
        <div className="buttons end">
          <button type="button" autoFocus onClick={close}>
            Close
          </button>
        </div>
      </Dialog>
    );
  return (
    <Dialog title={addsMac ? `Make this one of ${name}'s Macs?` : `Connect with ${name}?`} close={close}>
      {addsMac ? (
        <>
          <p className="soft">Only if you made this link yourself, on your main Mac, in the last 10 minutes. Whoever made it, and everybody they're connected with, can use this Mac from then on.</p>
          {network.people.length + network.myMacs.length > 0 && <p className="problem">What this Mac is connected with by itself ends.</p>}
        </>
      ) : (
        <p className="soft">You can then use each other's Macs while they're idle. You can disconnect at any time.</p>
      )}
      <Problem>{problem}</Problem>
      <div className="buttons end">
        {/* Any page in the browser can open this, so a stray Enter mustn't be a yes. */}
        <button type="button" autoFocus onClick={close}>
          Cancel
        </button>
        <button type="button" className="primary" onClick={() => attempt(act({ do: "connect" }))}>
          {addsMac ? "Add this Mac" : "Connect"}
        </button>
      </div>
    </Dialog>
  );
}

function YourMacs({ network: { isMain, myMacs }, hosts, advanced }: Props) {
  const [removing, setRemoving] = useState<{ person: string; mac: string } | "this" | null>(null);
  const [problem, attempt] = useProblem();
  return (
    <Panel title="Your Macs">
      <div>
        <div>This Mac</div>
        <p className="cap">{isMain ? "Your main Mac: people are invited here, and Macs added." : "It follows your main Mac. People are invited there, and Macs added or removed."}</p>
      </div>
      {myMacs.map(({ host: id, person }) => {
        const host = hosts.find((h) => h.id === id);
        return (
          host && (
            <Mac key={id} host={host} advanced={advanced}>
              {person && (
                <p>
                  <button type="button" className="danger quiet" aria-label={`Remove ${host.mac}`} onClick={() => setRemoving({ person, mac: host.mac })}>
                    Remove…
                  </button>
                </p>
              )}
            </Mac>
          )
        );
      })}
      <Problem>{problem}</Problem>
      <div className="buttons">
        {isMain ? (
          <button type="button" onClick={() => attempt(act({ do: "addMac" }))}>
            Add another Mac…
          </button>
        ) : (
          <button type="button" className="danger" onClick={() => setRemoving("this")}>
            Take this Mac out…
          </button>
        )}
      </div>
      {removing && (
        <Dialog title={removing === "this" ? "Take this Mac out?" : `Remove ${removing.mac}?`} close={() => setRemoving(null)}>
          <p className="soft">
            {removing === "this" ? "This Mac" : "That Mac"} can't use your connections' Macs any more, and they can't use it. Runs between them end. Your connections stay on your main Mac.
          </p>
          <div className="buttons end">
            <button type="button" autoFocus onClick={() => setRemoving(null)}>
              Cancel
            </button>
            <button
              type="button"
              className="danger"
              onClick={() => {
                setRemoving(null);
                void attempt(act(removing === "this" ? { do: "leaveMain" } : { do: "removeMac", person: removing.person }));
              }}
            >
              {removing === "this" ? "Take it out" : "Remove"}
            </button>
          </div>
        </Dialog>
      )}
    </Panel>
  );
}

/** On the main Mac, until the link is used. */
function AddMac({ link }: { link: string }) {
  const [problem, attempt] = useProblem();
  const stop = () => void attempt(act({ do: "stopAdding" }));
  return (
    <Dialog title="Add another Mac" close={stop}>
      <p className="soft">Open this link on your other Mac within 10 minutes. It works once, and whoever opens it becomes one of your Macs, so send it only to yourself. Everybody you're connected with can then use that Mac too, and it can use theirs.</p>
      <pre className="link" tabIndex={0}>
        {link}
      </pre>
      <Problem>{problem}</Problem>
      <div className="buttons end">
        <button type="button" onClick={stop}>
          Cancel
        </button>
        <CopyButton what="the link for your other Mac" text={link} className="primary">
          Copy link
        </CopyButton>
      </div>
    </Dialog>
  );
}

/** On the other Mac, until the main one has heard of it. */
function Joining({ asked: { name, problem: ended } }: { asked: WaitingView }) {
  const [problem, attempt] = useProblem();
  return (
    <Panel title={ended ? "That link can't be used any more" : `Becoming one of ${name}'s Macs`}>
      <p className="soft">{ended ? "It works once, for 10 minutes. Make a new one on your main Mac, under Network." : "This Mac is added once your main Mac is on too."}</p>
      <Problem>{problem}</Problem>
      <div className="buttons">
        <button type="button" onClick={() => attempt(act({ do: "leaveMain" }))}>
          {ended ? "Close" : "Cancel"}
        </button>
      </div>
    </Panel>
  );
}
