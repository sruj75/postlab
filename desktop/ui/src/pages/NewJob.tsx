import { useState } from "react";
import { act, chooseDataset } from "../api";
import type { AppView, DraftView, HostView, TrainSettings } from "../core";
import { rate } from "../format";
import { HostCard } from "../HostCard";
import { Note, NumberField, Panel, Problem } from "../ui";
import { AddHost } from "./Hosts";

const LENGTHS = [
  { name: "Quick", steps: 50 },
  { name: "Standard", steps: 100 },
  { name: "Thorough", steps: 300 },
];
const STANDARD: TrainSettings = { steps: 100, batchSize: 4, learningRate: 1e-4, rank: 32 };

export function NewJob({ draft, hosts, app }: { draft: DraftView; hosts: HostView[]; app: AppView }) {
  const { advanced } = app;
  const { settings, dataset, models } = draft;
  const [adding, setAdding] = useState(false);
  const host = hosts.find((h) => h.id === draft.hostId);
  const set = (change: Partial<TrainSettings>) => void act({ do: "changeDraft", change: { settings: { ...settings, ...change } } });
  const chosen = models.find((m) => m.id === draft.baseModel);
  const listed = chosen !== undefined;

  return (
    <div className="grid">
      <Panel className="form">
        <label className="field">
          <span>Model to teach</span>
          <select value={draft.baseModel} onChange={(e) => act({ do: "changeDraft", change: { baseModel: e.target.value } })}>
            {!listed && <option value={draft.baseModel}>{draft.baseModel || "Choose a model"}</option>}
            {models.map((m) => (
              <option key={m.id} value={m.id} disabled={!m.fits}>
                {m.name} (needs about {m.aboutGb} GB{!m.fits ? (draft.any ? ": too big for every Mac online" : ": too big for this host") : !m.tested && ", not tested by us"})
              </option>
            ))}
          </select>
          {chosen && <span className="cap">License: {chosen.licence}</span>}
        </label>
        {advanced && <CustomModel key={draft.baseModel} model={draft.baseModel} />}

        <div className="field" role="group" aria-labelledby="examples">
          <span id="examples">Examples to learn from</span>
          <div className="buttons">
            <button type="button" onClick={chooseDataset}>
              Choose a file…
            </button>
            <button type="button" onClick={() => act({ do: "useSample" })}>
              Use sample
            </button>
            <p role="status" className={!dataset || dataset.checking ? "cap" : dataset.ok ? "good" : "bad"}>
              {!dataset ? "118 examples that teach a model to talk like a pirate" : `${dataset.name}: ${dataset.result ?? "checking…"}`}
            </p>
          </div>
          {!dataset && <p className="cap">Your own file is a .jsonl: one example per line, as "messages" or "prompt"/"completion".</p>}
        </div>

        <div className="field" role="group" aria-labelledby="length">
          <span id="length">How long to train</span>
          <div className="choices">
            {LENGTHS.map(({ name, steps }) => (
              <button type="button" key={steps} aria-pressed={settings.steps === steps} onClick={() => set({ steps })}>
                {name}
                <span>{steps} steps</span>
              </button>
            ))}
          </div>
        </div>

        {advanced && (
          <>
            <div className="numbers">
              <NumberField label="Steps" value={settings.steps} save={(steps) => set({ steps: Math.round(steps) })} />
              <NumberField label="Batch size" value={settings.batchSize} save={(batchSize) => set({ batchSize: Math.round(batchSize) })} />
              <NumberField label="Learning rate" value={settings.learningRate} show={rate(settings.learningRate)} save={(learningRate) => set({ learningRate })} />
              <NumberField label="LoRA rank" value={settings.rank} save={(rank) => set({ rank: Math.round(rank) })} />
            </div>
            <details>
              <summary>The same job in Python</summary>
              <pre tabIndex={0}>{sdk(draft)}</pre>
            </details>
          </>
        )}
        {!advanced && draft.custom && (
          <div className="note">
            <p>
              Custom settings from Advanced are in use: {!listed && `${draft.baseModel}, `}
              {settings.steps} steps, batch {settings.batchSize}, rate {rate(settings.learningRate)}, rank {settings.rank}
              {!draft.any && `, only on ${hosts.find((h) => h.id === draft.hostId)?.name ?? "the Mac you picked"}`}.
            </p>
            <button type="button" onClick={() => act({ do: "changeDraft", change: { hostId: "", settings: STANDARD, ...(!listed && { baseModel: models[0]?.id }) } })}>
              Reset
            </button>
          </div>
        )}

        <Problem>{draft.problem}</Problem>
        <div className="row">
          <p className="cap">{draft.missing ?? `Trains on ${host?.name ?? "your host"}. Your examples go there encrypted, but that Mac's owner could read them.`}</p>
          <button type="button" className="primary" disabled={draft.missing != null} onClick={() => act({ do: "train" })}>
            Train
          </button>
        </div>
      </Panel>

      <div className="stack wide">
        <TrainOn draft={draft} hosts={hosts} app={app} add={() => setAdding(true)} />
        {host && <HostCard name={host.name} host={host} advanced={advanced} />}
      </div>
      {adding && <AddHost replacing={null} close={() => setAdding(false)} />}
    </div>
  );
}

function TrainOn({ draft, hosts, app, add }: { draft: DraftView; hosts: HostView[]; app: AppView; add: () => void }) {
  const { any, hostId, whyNot } = draft;
  const host = hosts.find((h) => h.id === hostId);
  return (
    <Panel title="Train on">
      {app.advanced ? (
        <select aria-label="Train on" value={any ? "" : (hostId ?? "gone")} onChange={(e) => act({ do: "changeDraft", change: { hostId: e.target.value } })}>
          <option value="">Any free Mac</option>
          {!any && !host && <option value="gone">The Mac you picked</option>}
          {hosts
            .filter((h) => h.canTakeJobs)
            .map((h) => (
              <option key={h.id} value={h.id}>
                Only {h.name}
              </option>
            ))}
        </select>
      ) : (
        <p>{any ? "Any free Mac" : `Only ${host?.name ?? "the Mac you picked"}`}</p>
      )}
      {any && (
        <p className="cap" role="status">
          {host
            ? `Right now that's ${host.name}. If it's taken when you press Train, the job goes to the next one.`
            : hosts.length
              ? "None of them can take this job right now."
              : app.findsMacs
                ? "Macs show up by themselves while their owners share them."
                : "Pair with another Mac first."}
        </p>
      )}
      {app.listProblem && <Note>{app.listProblem}</Note>}
      {!app.findsMacs && !host && (
        <button type="button" className={hosts.length ? "" : "primary"} onClick={add}>
          Add host…
        </button>
      )}
      {whyNot.length > 0 && (
        <ul className="plain cap">
          {whyNot.map((why) => (
            <li key={why}>{why}</li>
          ))}
        </ul>
      )}
    </Panel>
  );
}

function CustomModel({ model }: { model: string }) {
  const [text, setText] = useState(model);
  const save = () => text.trim() !== model && act({ do: "changeDraft", change: { baseModel: text.trim() } });
  return (
    <label className="field">
      <span className="cap">Or any of Unsloth's 4-bit models on Hugging Face</span>
      <input spellCheck={false} placeholder="unsloth/…-bnb-4bit" value={text} onChange={(e) => setText(e.target.value)} onBlur={save} onKeyDown={(e) => e.key === "Enter" && save()} />
    </label>
  );
}

const sdk = ({ baseModel, settings }: DraftView) => `import postlab
from postlab import types

# From the other Mac: Share this Mac, in Advanced
client = postlab.ServiceClient("postlab://pair?n=…&k=…")
trainer = client.create_lora_training_client(
    base_model=${JSON.stringify(baseModel)}, rank=${settings.rank})

for _ in range(${settings.steps}):
    step = trainer.forward_backward(next_batch(), "cross_entropy")  # ${settings.batchSize} of your examples
    trainer.optim_step(types.AdamParams(learning_rate=${rate(settings.learningRate)}))
    print(step.result().metrics["loss:sum"])`;
