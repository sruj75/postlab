// The pieces every page is made of.
import { type ReactNode, useEffect, useId, useRef, useState } from "react";
import { copyText } from "./api";
import type { Tone } from "./core";

export function Panel(props: { title?: string; className?: string; children: ReactNode }) {
  const { title, className = "", children } = props;
  return (
    <section className={`panel stack ${className}`} aria-label={title}>
      {title && <h2>{title}</h2>}
      {children}
    </section>
  );
}

export function Stat({ name, value, tone = "plain" }: { name: string; value: ReactNode; tone?: Tone }) {
  return (
    <div className="row">
      <dt>{name}</dt>
      <dd className={tone}>{value}</dd>
    </div>
  );
}

/** Small caps over a bold value, side by side. */
export function Readings({ children }: { children: ReactNode }) {
  return <dl className="readings">{children}</dl>;
}

export function Reading({ name, value, tone = "plain" }: { name: string; value: ReactNode; tone?: Tone }) {
  return (
    <div>
      <dt className="cap">{name}</dt>
      <dd className={`val ${tone}`}>{value}</dd>
    </div>
  );
}

export function Switch(props: { label: string; on: boolean; disabled?: boolean; change: (on: boolean) => void }) {
  return (
    <button
      type="button"
      className="switch"
      role="switch"
      aria-checked={props.on}
      aria-label={props.label}
      disabled={props.disabled}
      onClick={() => props.change(!props.on)}
    />
  );
}

export function Problem({ children }: { children: ReactNode }) {
  return children ? (
    <p className="problem" role="alert">
      {children}
    </p>
  ) : null;
}

export function Note({ children, action }: { children: ReactNode; action?: ReactNode }) {
  return (
    <div className="note">
      <p>{children}</p>
      {action}
    </div>
  );
}

/** `what` goes on after the words on it, for screen readers. */
export function CopyButton(props: { what: string; text: string; className?: string; children?: string }) {
  const { what, text, className, children = "Copy" } = props;
  const [copied, setCopied] = useState(false);
  const [problem, attempt] = useProblem();
  useEffect(() => {
    if (!copied) return;
    const timer = setTimeout(() => setCopied(false), 2000);
    return () => clearTimeout(timer);
  }, [copied]);
  return (
    <>
      <button type="button" className={className} aria-label={`${children} ${what}`} onClick={() => attempt(copyText(text).then(() => setCopied(true)))}>
        {copied ? "Copied" : children}
      </button>
      <span className="unseen" role="status">
        {copied && "Copied"}
      </span>
      <Problem>{problem}</Problem>
    </>
  );
}

/** Code or a command, with a button that copies it. */
export function Copy({ what, text }: { what: string; text: string }) {
  return (
    <div className="copy">
      <pre tabIndex={0}>{text}</pre>
      <CopyButton what={what} text={text} />
    </div>
  );
}

/** A chart's numbers, for whoever can't or doesn't want to read the chart. Made only when it's open. */
export function Table({ name, head, rows }: { name: string; head: string[]; rows: () => ReactNode[][] }) {
  return (
    <div className="scroll" tabIndex={0} role="region" aria-label={name}>
      <table>
        <thead>
          <tr>
            {head.map((title) => (
              <th key={title} scope="col">
                {title}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {rows().map((row, i) => (
            <tr key={i}>
              {row.map((cell, j) => (
                <td key={j}>{cell}</td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

export function AsTable(props: { name: string; head: string[]; rows: () => ReactNode[][] }) {
  const [open, setOpen] = useState(false);
  return (
    <details onToggle={(e) => setOpen(e.currentTarget.open)}>
      <summary>{props.name}</summary>
      {open && <Table {...props} />}
    </details>
  );
}

/** A number that's saved when it's done, not at every key. */
export function NumberField(props: { label: string; value: number; show?: string; save: (value: number) => void }) {
  const { label, value, show = String(value), save } = props;
  const [text, setText] = useState(show);
  useEffect(() => setText(show), [show]);
  const done = () => {
    const typed = Number(text);
    if (text.trim() && Number.isFinite(typed) && typed !== value) save(typed);
    else setText(show);
  };
  return (
    <label className="field">
      <span className="cap">{label}</span>
      <input
        inputMode="decimal"
        value={text}
        onChange={(e) => setText(e.target.value)}
        onBlur={done}
        onKeyDown={(e) => e.key === "Enter" && done()}
      />
    </label>
  );
}

/** A modal dialog. The browser keeps the focus inside, and Escape closes it. */
export function Dialog(props: { title: string; close: () => void; children: ReactNode }) {
  const { title, close, children } = props;
  const dialog = useRef<HTMLDialogElement>(null);
  const id = useId();
  useEffect(() => {
    const element = dialog.current;
    element?.showModal();
    return () => element?.close();
  }, []);
  return (
    <dialog
      ref={dialog}
      aria-labelledby={id}
      onCancel={(e) => {
        e.preventDefault();
        close();
      }}
    >
      <div className="stack">
        <h2 id={id}>{title}</h2>
        {children}
      </div>
    </dialog>
  );
}

/** Asks before something that can't be undone. Cancel has the focus. */
export function Confirm(props: {
  title: string;
  yes: string;
  confirm: () => void;
  close: () => void;
  children: ReactNode;
}) {
  return (
    <Dialog title={props.title} close={props.close}>
      <p className="soft">{props.children}</p>
      <div className="buttons end">
        <button type="button" autoFocus onClick={props.close}>
          Cancel
        </button>
        <button
          type="button"
          className="danger"
          onClick={() => {
            props.close();
            props.confirm();
          }}
        >
          {props.yes}
        </button>
      </div>
    </Dialog>
  );
}

/** The time, again every second while `running`. */
export function useNow(running: boolean) {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    if (!running) return;
    setNow(Date.now());
    const timer = setInterval(() => setNow(Date.now()), 1000);
    return () => clearInterval(timer);
  }, [running]);
  return now;
}

/** Runs an action and keeps what went wrong, to show beside it. */
export function useProblem() {
  const [problem, setProblem] = useState<string | null>(null);
  const attempt = async <T,>(action: Promise<T>) => {
    setProblem(null);
    try {
      return await action;
    } catch (why) {
      setProblem(String(why));
    }
  };
  return [problem, attempt] as const;
}
