import { type ReactNode, useEffect, useState } from "react";
import { act } from "../api";
import type { AskingView, ConnectionsView, HostView, PersonView, RequestView, WaitingView } from "../core";
import { gb, lastSeen, shortId } from "../format";
import { CopyButton, Dialog, Note, Panel, Problem, useNow, useProblem } from "../ui";

type Props = { connections: ConnectionsView; hosts: HostView[]; advanced: boolean };

export function Connections({ connections, hosts, advanced }: Props) {
  const { name, requests, people, waiting, idle, isMain, joining } = connections;
  const [leaving, setLeaving] = useState<PersonView | null>(null);
  const [problem, attempt] = useProblem();
  if (name == null && !joining) return <FirstName />;
  const mine = <YourMacs connections={connections} hosts={hosts} advanced={advanced} />;
  const adding = isMain && (connections.adding || connections.newMac) && <AddMac connections={connections} />;
  if (joining || (!people.length && !requests.length && !waiting.length))
    return (
      <div className="lonely stack">
        {joining && <Joining asked={joining} />}
        {isMain && !joining && <YourLink connections={connections}>Send it to people whose Macs you'd like to use, or post it anywhere. It only lets them ask: nobody is connected until you accept.</YourLink>}
        {!isMain && <p className="soft">You aren't connected with anyone yet. Connect on your main Mac, and this one follows.</p>}
        {!joining && mine}
        {isMain && name != null && !joining && <You name={name} />}
        {adding}
      </div>
    );
  return (
    <div className="grid">
      <div className="stack wide">
        <Problem>{problem}</Problem>
        {requests.length > 0 && (
          <ul className="list" aria-label="Requests">
            {requests.map((request) => (
              <Request key={request.person} request={request} attempt={attempt} />
            ))}
          </ul>
        )}
        {people.length > 0 && (
          <>
            <p className="soft" role="status">
              {people.length} {people.length === 1 ? "connection" : "connections"} · {idle ? `${idle} idle ${idle === 1 ? "Mac" : "Macs"} for your runs right now` : "no idle Mac right now"}
            </p>
            <ul className="list" aria-label="Connections">
              {people.map((person) => (
                <Person key={person.person} person={person} hosts={hosts} advanced={advanced} leave={isMain ? () => setLeaving(person) : null} />
              ))}
            </ul>
          </>
        )}
        {waiting.length > 0 && (
          <ul className="list" aria-label="Waiting">
            {waiting.map((asked) => (
              <Waiting key={asked.person} asked={asked} attempt={attempt} />
            ))}
          </ul>
        )}
        <Panel title="Good to know">
          <p className="soft">PostLab picks an idle Mac by itself, so there's nothing to choose here.</p>
          <p className="soft">
            <b>The owner of a Mac that works on your run could read your examples.</b> They're encrypted on the way and never saved there, which makes them hard to read, but that Mac has to open them to train.
          </p>
          <p className="soft">Connected people can't run programs on your Mac or see your files. Your Macs and theirs do learn each other's internet address.</p>
        </Panel>
      </div>
      <div className="stack wide">
        {isMain && <YourLink connections={connections}>Post it anywhere. It only lets people ask.</YourLink>}
        {mine}
        {isMain && name != null && <You name={name} />}
        {adding}
      </div>
      {leaving && <Leave person={leaving} attempt={attempt} close={() => setLeaving(null)} />}
    </div>
  );
}

type Attempt = (action: Promise<void>) => void;

/** The link, and in the app itself also what to do with somebody else's. */
export function YourLink({ connections, only = false, children }: { connections: ConnectionsView; only?: boolean; children: ReactNode }) {
  const { link, problem } = connections;
  const [asking, setAsking] = useState<"new" | "paste" | null>(null);
  const [failed, attempt] = useProblem();
  return (
    <Panel title="Your link">
      <p className="soft">{children}</p>
      {link ? (
        <pre className="link" tabIndex={0}>
          {link}
        </pre>
      ) : (
        !problem && <p className="cap">Making your link…</p>
      )}
      {problem && <Note>{problem}</Note>}
      {link && (
        <div className="buttons">
          <CopyButton what="your link" text={link} className="primary">
            Copy link
          </CopyButton>
          {!only && (
            <button type="button" onClick={() => setAsking("new")}>
              New link…
            </button>
          )}
        </div>
      )}
      <Problem>{failed}</Problem>
      {!only && (
        <>
          <hr />
          <p className="soft">Got somebody's link? Open it, or paste it here.</p>
          <div className="buttons">
            <button type="button" onClick={() => setAsking("paste")}>
              Connect with a link…
            </button>
          </div>
        </>
      )}
      {asking === "paste" && <Paste close={() => setAsking(null)} />}
      {asking === "new" && (
        <Dialog title="Make a new link?" close={() => setAsking(null)}>
          <p className="soft">The old link stops working, and requests you haven't answered are dropped. Your connections stay.</p>
          <div className="buttons end">
            <button type="button" onClick={() => setAsking(null)}>
              Cancel
            </button>
            <button
              type="button"
              className="primary"
              autoFocus
              onClick={() => {
                setAsking(null);
                void attempt(act({ do: "newLink" }));
              }}
            >
              Make a new link
            </button>
          </div>
        </Dialog>
      )}
    </Panel>
  );
}

function Request({ request: { person, name, number }, attempt }: { request: RequestView; attempt: Attempt }) {
  return (
    <li className="panel entry ask-row">
      <div className="open">
        <h2>{name} wants to connect</h2>
        <p className="soft">You could then use each other's Macs while they're idle.</p>
        <p className="cap">
          Not sure it's {name}? Ask them for their number. Yours is <b className="num">{number}</b>
        </p>
      </div>
      <button type="button" aria-label={`Decline ${name}`} onClick={() => attempt(act({ do: "decline", person }))}>
        Decline
      </button>
      <button type="button" className="primary" aria-label={`Accept ${name}`} onClick={() => attempt(act({ do: "accept", person }))}>
        Accept
      </button>
    </li>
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

function Waiting({ asked: { person, name, number, ended }, attempt }: { asked: WaitingView; attempt: Attempt }) {
  return (
    <li className="panel entry">
      <div className="open">
        <h2>{name}</h2>
        <p className="cap">
          {ended ? (
            `${name}'s link had ended, so they never saw that you asked. Ask them for the new one.`
          ) : (
            <>
              You asked. If {name} wonders whether it's you, your number is <b className="num">{number}</b>
            </>
          )}
        </p>
      </div>
      <b className={ended ? "warn" : "soft"}>{ended ? "Link ended" : "Waiting for an answer"}</b>
      <button type="button" aria-label={ended ? `Remove ${name}` : `Stop asking ${name}`} onClick={() => attempt(act({ do: "stopWaiting", person }))}>
        {ended ? "Remove" : "Cancel"}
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
      <p className="soft">To connect again, one of you has to ask again.</p>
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

function Paste({ close }: { close: () => void }) {
  const [text, setText] = useState("");
  const [problem, attempt] = useProblem();
  return (
    <Dialog title="Connect with a link" close={close}>
      <form
        className="stack"
        onSubmit={async (e) => {
          e.preventDefault();
          if (await attempt(act({ do: "openLink", text }).then(() => true))) close(); // then it asks
        }}
      >
        <label className="field">
          <span>Their link</span>
          <input autoFocus autoComplete="off" spellCheck={false} placeholder="https://…/connect#…" value={text} onChange={(e) => setText(e.target.value)} />
        </label>
        <Problem>{problem}</Problem>
        <div className="buttons end">
          <button type="button" onClick={close}>
            Cancel
          </button>
          <button type="submit" className="primary" disabled={!text.trim()}>
            Continue
          </button>
        </div>
      </form>
    </Dialog>
  );
}

/** After somebody's link was opened, here or by a click elsewhere. */
export function AskToConnect({ asking, connections }: { asking: AskingView; connections: ConnectionsView }) {
  const { name, addsMac, problem: bad } = asking;
  const { people, myMacs } = connections;
  const named = connections.name != null || addsMac;
  const [mine, setMine] = useState("");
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
  const ask = async () => {
    if (!named) await act({ do: "setName", name: mine });
    await act({ do: "askToConnect" });
  };
  return (
    <Dialog title={addsMac ? `Make this one of ${name}'s Macs?` : `Connect with ${name}?`} close={close}>
      <form
        className="stack"
        onSubmit={(e) => {
          e.preventDefault();
          void attempt(ask());
        }}
      >
        {addsMac ? (
          <>
            <p className="soft">Only if you are {name}. This Mac then uses the Macs of the same people as {name}'s main Mac, and they can use it.</p>
            {people.length + myMacs.length > 0 && <p className="problem">What this Mac is connected with by itself ends.</p>}
          </>
        ) : (
          <p className="soft">If {name} accepts, you can use each other's Macs while they're idle. You can disconnect at any time.</p>
        )}
        {!named && <NameField name={mine} change={setMine} />}
        <Problem>{problem}</Problem>
        <div className="buttons end">
          <button type="button" onClick={close}>
            Cancel
          </button>
          <button type="submit" className="primary" disabled={!named && !mine.trim()}>
            {addsMac ? "Add this Mac" : "Ask to connect"}
          </button>
        </div>
      </form>
    </Dialog>
  );
}

export function NameField({ name, change }: { name: string; change: (name: string) => void }) {
  return (
    <label className="field">
      <span>Your name</span>
      <input autoComplete="off" maxLength={40} placeholder="As your friends know you" value={name} onChange={(e) => change(e.target.value)} />
    </label>
  );
}

const SEEN = "Only people you're connected with, or ask, see it.";

/** On a Mac from before connections. */
function FirstName() {
  const [name, setName] = useState("");
  const [problem, attempt] = useProblem();
  return (
    <form
      className="lonely"
      onSubmit={(e) => {
        e.preventDefault();
        void attempt(act({ do: "setName", name }));
      }}
    >
      <Panel title="PostLab now connects people">
        <p className="soft">You use the Macs of people you're connected with, and they use yours. One of you asks, the other accepts. Nobody else can use this Mac any more, so also connect with those whose Macs you used before.</p>
        <NameField name={name} change={setName} />
        <p className="cap">{SEEN} There's no account.</p>
        <Problem>{problem}</Problem>
        <div className="buttons">
          <button type="submit" className="primary" disabled={!name.trim()}>
            Get your link
          </button>
        </div>
      </Panel>
    </form>
  );
}

/** Saved when it's done, not at every key: everybody connected is told. */
function You({ name }: { name: string }) {
  const [text, setText] = useState(name);
  const [problem, attempt] = useProblem();
  useEffect(() => setText(name), [name]);
  const save = () => {
    if (!text.trim()) setText(name);
    else if (text.trim() !== name) void attempt(act({ do: "setName", name: text }));
  };
  return (
    <Panel title="You">
      <label className="field">
        <span>Name</span>
        <input autoComplete="off" maxLength={40} value={text} onChange={(e) => setText(e.target.value)} onBlur={save} onKeyDown={(e) => e.key === "Enter" && save()} />
      </label>
      <Problem>{problem}</Problem>
      <p className="cap">{SEEN}</p>
    </Panel>
  );
}

function YourMacs({ connections, hosts, advanced }: { connections: ConnectionsView; hosts: HostView[]; advanced: boolean }) {
  const { isMain, myMacs } = connections;
  const [removing, setRemoving] = useState<{ person: string; mac: string } | "this" | null>(null);
  const [problem, attempt] = useProblem();
  return (
    <Panel title="Your Macs">
      <div>
        <div>This Mac</div>
        <p className="cap">{isMain ? "Your main Mac: requests are answered here." : "It follows your main Mac. Requests are answered there, and Macs added or removed."}</p>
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

/** On the main Mac, from making the link to comparing the numbers. */
function AddMac({ connections: { adding, newMac } }: { connections: ConnectionsView }) {
  const [problem, attempt] = useProblem();
  const stop = () => void attempt(act({ do: "stopAdding" }));
  if (newMac)
    return (
      <Dialog title="Is this your Mac?" close={stop}>
        <p className="soft">A Mac opened the link and shows a number. Add it only if that's the same as this one:</p>
        <p className="big num">{newMac.number}</p>
        <Problem>{problem}</Problem>
        <div className="buttons end">
          <button type="button" autoFocus onClick={stop}>
            It's another number
          </button>
          <button type="button" className="primary" onClick={() => attempt(act({ do: "confirmMac", person: newMac.person }))}>
            It's the same
          </button>
        </div>
      </Dialog>
    );
  return (
    <Dialog title="Add another Mac" close={stop}>
      <p className="soft">Open this link on your other Mac within 10 minutes. It works once, so send it only to yourself. Everybody you're connected with can then use that Mac too, and it can use theirs.</p>
      {adding?.link ? (
        <pre className="link" tabIndex={0}>
          {adding.link}
        </pre>
      ) : (
        <p className="cap">Making the link…</p>
      )}
      <Problem>{problem}</Problem>
      <div className="buttons end">
        <button type="button" onClick={stop}>
          Cancel
        </button>
        {adding?.link && (
          <CopyButton what="the link for your other Mac" text={adding.link} className="primary">
            Copy link
          </CopyButton>
        )}
      </div>
    </Dialog>
  );
}

/** On the other Mac, until the main one agrees. */
function Joining({ asked: { name, number, ended } }: { asked: WaitingView }) {
  const [problem, attempt] = useProblem();
  return (
    <Panel title={ended ? "That link had ended" : "Confirm it on your main Mac"}>
      {ended ? (
        <p className="soft">It works once, for 10 minutes. Make a new one on {name}'s main Mac, under Connections.</p>
      ) : (
        <>
          <p className="soft">PostLab on {name}'s main Mac asks whether the number is the same. This Mac's is:</p>
          <p className="big num">{number}</p>
        </>
      )}
      <Problem>{problem}</Problem>
      <div className="buttons">
        <button type="button" onClick={() => attempt(act({ do: "leaveMain" }))}>
          {ended ? "Close" : "Cancel"}
        </button>
      </div>
    </Panel>
  );
}
