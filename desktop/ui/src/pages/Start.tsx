import { useState } from "react";
import { act } from "../api";
import type { AppView, DraftView } from "../core";
import { copyCommands, FIRST_MODEL, isReady, MODELS, proofOf, RECIPES, type Recipe, script } from "../recipes";
import { Confirm, Copy, Note, Panel, Problem, useProblem } from "../ui";

const OWN_CODE = `from postlab import ServiceClient, types

client = ServiceClient()
trainer = client.create_lora_training_client(
    base_model="${FIRST_MODEL}", rank=32).result()

adam = types.AdamParams(learning_rate=1e-4)
for batch in my_batches:
    trainer.forward_backward(batch, "cross_entropy")
    trainer.optim_step(adam)

trainer.save_weights_for_sampler("mine").result()`;

export function Start({ draft, app }: { draft: DraftView; app: AppView }) {
  return (
    <div className="stack wide">
      {app.scripts.problem && <Note>{app.scripts.problem}</Note>}
      <div className="halves">
        <UseRecipe draft={draft} />
        <OwnCode advanced={app.advanced} />
        <Panel title="Or ask your coding agent">
          <Copy what="the sentence" text="Use PostLab to train Qwen 3 0.6B on support-chats.jsonl so it answers like our support team." />
          <p className="cap">Once, so it knows how:</p>
          <Copy what="the command for your agent" text="postlab skills install" />
        </Panel>
        <Panel title="First time? Install it once">
          <Copy what="the install command" text={app.scripts.install} />
          <p className="cap">In your own Python, 3.11 or newer. Keep PostLab open while you train.</p>
        </Panel>
      </div>
      <div className="row">
        <p className="cap">Whichever way it starts, it shows up in Jobs by itself.</p>
        <button type="button" onClick={() => act({ do: "showPage", page: "newJob" })}>
          No code: use the form…
        </button>
      </div>
    </div>
  );
}

function UseRecipe({ draft }: { draft: DraftView }) {
  const [name, setName] = useState(RECIPES[0].name);
  const recipe = RECIPES.find((r) => r.name === name) ?? RECIPES[0];
  return (
    <Panel title="Use a recipe" className="recipes">
      <p className="cap">Proven ways to train. Pick one, put in your data, start.</p>
      <div className="shelf">
        <ul className="plain pick" aria-label="Recipes">
          {RECIPES.map((r) => (
            <li key={r.name}>
              <button type="button" aria-pressed={r === recipe} onClick={() => setName(r.name)}>
                {r.title}
                {!isReady(r) && <span className="cap">later</span>}
              </button>
            </li>
          ))}
        </ul>
        <Chosen key={name} recipe={recipe} draft={draft} />
      </div>
    </Panel>
  );
}

function Chosen({ recipe, draft }: { recipe: Recipe; draft: DraftView }) {
  const [model, setModel] = useState(FIRST_MODEL);
  const [sample, setSample] = useState(false);
  const [open, setOpen] = useState(false);
  const { code } = recipe;
  const about = (
    <>
      <p className="soft">{recipe.does}</p>
      <div className="field">
        <span className="cap">You bring</span>
        <p>{recipe.brings}</p>
      </div>
    </>
  );
  if (!code || !isReady(recipe))
    return (
      <div className="stack">
        {about}
        {recipe.note && <p className="cap">{recipe.note}</p>}
        <Note>{code ? "Not proven yet, so it comes in a later version." : "Comes in a later version."}</Note>
      </div>
    );
  const proof = proofOf(recipe, model);
  return (
    <div className="stack">
      {about}
      <label className="field">
        <span className="cap">Model</span>
        <select value={model} onChange={(e) => setModel(e.target.value)}>
          {MODELS.map((m) => (
            <option key={m.name} value={m.name}>
              {m.title}
              {draft.models.some((d) => d.id === m.file && !d.fits) && " (too big for the Macs online)"}
            </option>
          ))}
        </select>
      </label>
      <p className="cap" role="status">
        {proof ? `Proven on this model: ${proof} of ${proof} test runs beat the untrained model.` : "Not proven on this model yet. It works, but check the result."}
      </p>
      <Copy what="the code" text={script(recipe, model, sample)} />
      {sample ? (
        <p className="cap">Public examples, for a first look.</p>
      ) : (
        <>
          <p className="cap">Your file has one example on each line. With 20 or more, a tenth is held back to check on. A line looks like this:</p>
          <pre tabIndex={0}>{code.line}</pre>
        </>
      )}
      <div className="buttons">
        {code.sample && (
          <button type="button" onClick={() => setSample(!sample)}>
            {sample ? "Use my own data" : "Try a sample"}
          </button>
        )}
        <button type="button" aria-expanded={open} onClick={() => setOpen(!open)}>
          {open ? "Close the code" : "Open the code"}
        </button>
      </div>
      {open && (
        <>
          <p className="soft">Need more control? Take the recipe's own code, change anything in it, and start it.</p>
          <Copy what="the commands" text={copyCommands(recipe, model)} />
          <pre tabIndex={0} role="region" aria-label="The recipe's code">
            {code.source}
          </pre>
        </>
      )}
    </div>
  );
}

function OwnCode({ advanced }: { advanced: boolean }) {
  const [asking, setAsking] = useState(false);
  const [problem, attempt] = useProblem();
  return (
    <Panel title="Use your own code">
      <p className="soft">You write the loop, the data and the loss. PostLab finds the Macs.</p>
      <Copy what="the script" text={OWN_CODE} />
      <p className="cap">Start it like this, also a training script you already have:</p>
      <Copy what="the command" text="postlab start my_script.py" />
      {advanced && (
        <div className="row">
          <p className="cap">PostLab gives scripts its address and key by itself.</p>
          <button type="button" onClick={() => setAsking(true)}>
            New key…
          </button>
        </div>
      )}
      <Problem>{problem}</Problem>
      {asking && (
        <Confirm title="Make a new key for scripts?" yes="New key" close={() => setAsking(false)} confirm={() => attempt(act({ do: "newScriptKey" }))}>
          The old key stops working at once. A script that's running now loses its connection.
        </Confirm>
      )}
    </Panel>
  );
}
