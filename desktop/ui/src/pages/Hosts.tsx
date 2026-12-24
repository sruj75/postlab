import { useState } from "react";
import { act } from "../api";
import type { AppView, HostView } from "../core";
import { gb, shortId } from "../format";
import { Confirm, Dialog, Note, Panel, Problem, useProblem } from "../ui";

export function Hosts({ hosts, app }: { hosts: HostView[]; app: AppView }) {
  const { advanced, findsMacs, listProblem } = app;
  const [adding, setAdding] = useState<HostView | "new" | null>(null);
  const [renaming, setRenaming] = useState<HostView | null>(null);
  const [removing, setRemoving] = useState<HostView | null>(null);
  return (
    <div className="stack wide">
      {listProblem && <Note>{listProblem}</Note>}
      <ul className="list">
        {hosts.map((host) => (
          <Host key={host.id} host={host} advanced={advanced} pairAgain={() => setAdding(host)} rename={() => setRenaming(host)} remove={() => setRemoving(host)} />
        ))}
      </ul>
      {findsMacs && !hosts.length && (
        <Panel title="No other Mac is online yet">
          <p className="soft">Macs show up here by themselves while their owners share them in PostLab.</p>
        </Panel>
      )}
      {(advanced || !findsMacs) && (
        <Panel title="Pair by hand">
          <p className="soft">
            {findsMacs && "For a Mac that should stay here also when it's offline. "}
            On the other Mac, open PostLab → Share this Mac{findsMacs && ", in Advanced,"} and press Copy pairing code. Paste the code here.
          </p>
          <div className="buttons">
            <button type="button" className={findsMacs ? "" : "primary"} onClick={() => setAdding("new")}>
              Add host…
            </button>
          </div>
        </Panel>
      )}
      {adding && <AddHost replacing={adding === "new" ? null : adding} close={() => setAdding(null)} />}
      {renaming && <Rename host={renaming} close={() => setRenaming(null)} />}
      {removing && (
        <Confirm title={`Remove ${removing.name}?`} yes="Remove" close={() => setRemoving(null)} confirm={() => act({ do: "removeHost", id: removing.id })}>
          Its key is deleted from this Mac. {findsMacs ? "If it's shared and online, it comes back by itself." : "To use it again, pair with a new code."}
        </Confirm>
      )}
    </div>
  );
}

function Host(props: { host: HostView; advanced: boolean; pairAgain: () => void; rename: () => void; remove: () => void }) {
  const { host, advanced } = props;
  const { specs, path } = host;
  return (
    <li className="panel entry">
      <div className="open">
        <h2>{host.name}</h2>
        {host.advice && <p className="soft">{host.advice}</p>}
        {!advanced && path?.relay && <p className="cap">Slower: it goes through a relay.</p>}
        {advanced && specs && (
          <p className="cap">
            {specs.chip}, {gb(specs.memoryGb)} · models up to {gb(specs.maxModelGb)} · macOS {specs.macos} · {specs.engine}
            {specs.onBattery && " · on battery"}
          </p>
        )}
        {advanced && (path || host.endpointId) && (
          <p className="cap">
            {[path && (path.relay ? "Through a relay" : "Direct"), path?.rttMs != null && `${Math.round(path.rttMs)} ms`, host.endpointId && `endpoint ${shortId(host.endpointId)}`]
              .filter(Boolean)
              .join(" · ")}
          </p>
        )}
      </div>
      <b className={host.tone}>{host.status}</b>
      {host.heldBy && (
        <button type="button" onClick={() => act({ do: "openJob", id: host.heldBy })}>
          Open job
        </button>
      )}
      {host.needsPairing && (
        <button type="button" className="primary" onClick={props.pairAgain}>
          Pair again…
        </button>
      )}
      <button type="button" aria-label={`Rename ${host.name}`} onClick={props.rename}>
        Rename…
      </button>
      {!host.listed && (
        <button type="button" className="danger" aria-label={`Remove ${host.name}`} onClick={props.remove}>
          Remove…
        </button>
      )}
    </li>
  );
}

export function AddHost({ replacing, close }: { replacing: HostView | null; close: () => void }) {
  const [code, setCode] = useState("");
  const [name, setName] = useState(replacing?.givenName ?? "");
  const [problem, attempt] = useProblem();
  const add = async () => {
    const added = await attempt(act({ do: "addHost", code, name, replacing: replacing?.id ?? null }).then(() => true));
    if (added) close();
  };
  return (
    <Dialog title={replacing ? `Pair with ${replacing.name} again` : "Add host"} close={close}>
      <form
        className="stack"
        onSubmit={(e) => {
          e.preventDefault();
          void add();
        }}
      >
        <p className="soft">
          {replacing
            ? "PostLab now connects a new way, from any network. Your friend updates PostLab too, then sends you a new code from Share this Mac."
            : "The other Mac shows the code under Share this Mac, in Advanced."}
        </p>
        <label className="field">
          <span>Pairing code</span>
          <input autoFocus autoComplete="off" spellCheck={false} placeholder="postlab://pair?n=…&k=…" value={code} onChange={(e) => setCode(e.target.value)} />
        </label>
        <label className="field">
          <span>Name</span>
          <input autoComplete="off" placeholder="Its chip and memory, if left empty" value={name} onChange={(e) => setName(e.target.value)} />
        </label>
        <Problem>{problem}</Problem>
        <div className="buttons end">
          <button type="button" onClick={close}>
            Cancel
          </button>
          <button type="submit" className="primary" disabled={!code.trim()}>
            {replacing ? "Pair" : "Add"}
          </button>
        </div>
      </form>
    </Dialog>
  );
}

function Rename({ host, close }: { host: HostView; close: () => void }) {
  const [name, setName] = useState(host.givenName ?? "");
  return (
    <Dialog title="Rename host" close={close}>
      <form
        className="stack"
        onSubmit={(e) => {
          e.preventDefault();
          void act({ do: "renameHost", id: host.id, name });
          close();
        }}
      >
        <label className="field">
          <span>Name</span>
          <input autoFocus autoComplete="off" value={name} onChange={(e) => setName(e.target.value)} />
        </label>
        <p className="cap">Only you see this name. Leave it empty to use the Mac's chip and memory.</p>
        <div className="buttons end">
          <button type="button" onClick={close}>
            Cancel
          </button>
          <button type="submit" className="primary">
            Rename
          </button>
        </div>
      </form>
    </Dialog>
  );
}
