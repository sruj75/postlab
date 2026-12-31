// The link that connects people with the user, how long it works and for how many.
import { useEffect, useRef, useState } from "react";
import { act } from "../api";
import type { InvitationView, NetworkView } from "../core";
import { left, since } from "../format";
import { CopyButton, Dialog, Problem, useNow, useProblem } from "../ui";

export type InviteStep = "link" | "settings" | "all";
const TITLES: Record<InviteStep, string> = { link: "Invite people", settings: "Change link", all: "All links" };

/** The link and one way on from it at a time. It opens at `first`, and that's where it ends. */
export function InviteDialog({ network, first, close }: { network: NetworkView; first: InviteStep; close: () => void }) {
  const [step, setStep] = useState(first);
  const body = useRef<HTMLDivElement>(null);
  const back = () => (step === first ? close() : setStep(first));
  const { invitations } = network;
  const focus = () => (body.current?.querySelector<HTMLElement>("[data-first]") ?? body.current?.closest("dialog")?.querySelector("button"))?.focus();
  useEffect(focus, [step]);
  // What had it may have gone with a link, or the link is only here now.
  useEffect(() => {
    if (document.activeElement === document.body || (step === "link" && invitations.length === 1)) focus();
  }, [invitations.length]);
  return (
    <Dialog title={TITLES[step]} close={close} back={step === first ? undefined : back} cross>
      <div className="stack" ref={body}>
        {step === "link" && (
          <>
            <p className="soft">Whoever presses this link is connected with you.</p>
            <InviteLink network={network} open={setStep} />
          </>
        )}
        {step === "settings" && <Settings now={invitations[0]} done={back} />}
        {step === "all" && <AllLinks network={network} />}
      </div>
    </Dialog>
  );
}

/** The newest link that still works. If there's none, one is made. */
export function InviteLink({ network: { name, invitations }, open }: { network: NetworkView; open: (step: InviteStep) => void }) {
  const [problem, attempt] = useProblem();
  const newest = invitations.at(0);
  const missing = !newest;
  const make = () => void attempt(act({ do: "invite" }));
  useEffect(() => {
    if (missing) make();
  }, [missing]);
  return (
    <div className="stack">
      <div className="linkbox">
        <output aria-label="Your invite link">{newest?.link.replace("https://", "") ?? (problem ? "No link yet" : "Making your link…")}</output>
        {newest ? (
          <CopyButton key={newest.id} what="invite link" text={newest.link} className="primary" first />
        ) : (
          problem && (
            <button type="button" onClick={make}>
              Try again
            </button>
          )
        )}
      </div>
      <Problem>{problem}</Problem>
      {newest && (
        <div className="row soft">
          <Terms link={newest} key={newest.id} />
          <button type="button" className="plain-link" aria-label="Change how long the link works, and for how many" onClick={() => open("settings")}>
            Change
          </button>
        </div>
      )}
      <hr />
      <div className="row soft">
        <Name name={name} />
        {newest && (
          <button type="button" className="plain-link" onClick={() => open("all")}>
            All links ({invitations.length})
          </button>
        )}
      </div>
    </div>
  );
}

const people = (places: number) => (places === 1 ? "1 person" : `${places} people`);

function Terms({ link: { until, places, used } }: { link: InvitationView }) {
  const now = useNow(false);
  const taken = places != null && used > 0 ? `, ${used} joined` : "";
  return (
    <span>
      {until == null ? "Never ends" : `Ends in ${left(until, now)}`}, for {places == null ? "any number of people" : people(places)}
      {taken}
    </span>
  );
}

const DAYS: [number | null, string][] = [[1, "1 day"], [7, "7 days"], [30, "30 days"], [null, "Never"]];
const PLACES: [number | null, string][] = [[1, "1"], [5, "5"], [10, "10"], [25, "25"], [null, "No limit"]];

/** It starts with those of the link they were asked to change. */
export function Settings({ now, done }: { now?: InvitationView; done: () => void }) {
  const [days, setDays] = useState(now ? now.until && Math.round((now.until - now.made) / 864e5) : 7);
  const [places, setPlaces] = useState(now?.places ?? null);
  const [problem, attempt] = useProblem();
  const forEver = days == null && places == null;
  return (
    <form
      className="stack wide"
      onSubmit={async (e) => {
        e.preventDefault();
        if (await attempt(act({ do: "newLink", days, places }).then(() => true))) done();
      }}
    >
      <Pills label="Ends after" options={DAYS} value={days} choose={setDays} first />
      <Pills label="How many people" options={PLACES} value={places} choose={setPlaces} />
      <p className="soft" role="status">
        {forEver ? "Anyone who ever gets this link can connect with you, until you cancel it." : "You get a new link. The one you sent before keeps working."}
      </p>
      <Problem>{problem}</Problem>
      <div className="buttons end">
        <button type="submit" className="primary">
          Get new link
        </button>
      </div>
    </form>
  );
}

function Pills<T extends number | null>(props: { label: string; options: [T, string][]; value: T; choose: (value: T) => void; first?: boolean }) {
  const { label, options, value, choose, first } = props;
  return (
    <fieldset>
      <legend>{label}</legend>
      <div className="pills">
        {options.map(([option, words]) => (
          <label key={words}>
            <input type="radio" name={label} className="unseen" checked={option === value} onChange={() => choose(option)} data-first={first && option === value ? "" : undefined} />
            <span>{words}</span>
          </label>
        ))}
      </div>
    </fieldset>
  );
}

const NAMES = 3;

/** "Asha, Ben, Dina and 4 more joined". Whoever left since is one of those. */
function whoJoined(link: InvitationView, network: NetworkView) {
  const names = network.people.filter(({ person }) => link.people.includes(person)).map(({ name }) => name);
  const shown = names.slice(0, NAMES);
  const more = link.used - shown.length;
  if (!link.used) return "Nobody joined yet";
  if (!shown.length) return `${link.used} joined and left`;
  return `${shown.join(", ")}${more > 0 ? ` and ${more} more` : ""} joined`;
}

export function AllLinks({ network }: { network: NetworkView }) {
  const [problem, attempt] = useProblem();
  const now = useNow(false);
  return (
    <>
      <ul className="lines">
        {network.invitations.map((link) => {
          const made = since(link.made, now);
          return (
            <li key={link.id} className="row">
              <div>
                <b>{whoJoined(link, network)}</b>
                <p className="cap">
                  Made {made} · {link.until == null ? "never ends" : `ends in ${left(link.until, now)}`}
                  {link.places != null && ` · for ${people(link.places)}`}
                </p>
              </div>
              <button type="button" className="plain-link danger" aria-label={`Cancel link made ${made}`} onClick={() => attempt(act({ do: "cancelInvitation", id: link.id }))}>
                Cancel link
              </button>
            </li>
          );
        })}
      </ul>
      <Problem>{problem}</Problem>
      <p className="cap">{network.invitations.length ? "Cancelling a link disconnects nobody." : "No link of yours works any more."}</p>
    </>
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
      <p>
        {`They see you as ${name}`} ·{" "}
        <button type="button" className="plain-link" ref={change} onClick={() => setText(name)}>
          Change name
        </button>
      </p>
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
