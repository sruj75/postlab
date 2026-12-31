// The pieces every page is made of.
import { type ReactNode, useEffect, useId, useRef, useState } from "react";
import { copyText } from "./api";
import type { Tone } from "./core";
import { Icon } from "./icons";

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
export function CopyButton(props: { what: string; text: string; className?: string; children?: string; first?: boolean }) {
  const { what, text, className, children = "Copy", first } = props;
  const [copied, setCopied] = useState(false);
  const [problem, attempt] = useProblem();
  useEffect(() => {
    if (!copied) return;
    const timer = setTimeout(() => setCopied(false), 2000);
    return () => clearTimeout(timer);
  }, [copied]);
  return (
    <>
      <button type="button" className={className} data-first={first ? "" : undefined} aria-label={`${children} ${what}`} onClick={() => attempt(copyText(text).then(() => setCopied(true)))}>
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

/** A modal dialog. The browser keeps the focus inside, and Escape closes it. `cross`: it has no
 *  button of its own that does. */
export function Dialog(props: { title: string; close: () => void; back?: () => void; cross?: boolean; children: ReactNode }) {
  const { title, close, back, cross, children } = props;
  const dialog = useRef<HTMLDialogElement>(null);
  const id = useId();
  useEffect(() => {
    const element = dialog.current;
    const before = document.activeElement;
    element?.showModal();
    return () => {
      element?.close();
      // The browser gives it back only while the dialog is still on the page.
      if (before instanceof HTMLElement && before.isConnected) before.focus({ preventScroll: true });
    };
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
        <div className="title">
          {back && (
            <button type="button" className="round" aria-label="Back" onClick={back}>
              <Icon name="back" />
            </button>
          )}
          <h2 id={id}>{title}</h2>
        </div>
        {children}
      </div>
      {cross && (
        <button type="button" className="round cross" aria-label="Close" onClick={close}>
          <Icon name="close" />
        </button>
      )}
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

/** What can be done with somebody or something, behind three dots. As in the WAI-ARIA menu button
 *  pattern: arrows move, Escape and Tab close. */
export function Menu({ name, items }: { name: string; items: [string, () => void][] }) {
  const [open, setOpen] = useState(false);
  const button = useRef<HTMLButtonElement>(null);
  const list = useRef<HTMLDivElement>(null);
  const id = useId();
  const entries = () => [...(list.current?.querySelectorAll<HTMLElement>("[role=menuitem]") ?? [])];
  useEffect(() => {
    if (open) entries()[0]?.focus();
  }, [open]);
  const close = () => {
    setOpen(false);
    button.current?.focus();
  };
  const move = (key: string) => {
    const all = entries();
    const at = all.indexOf(document.activeElement as HTMLElement);
    const to = { ArrowDown: at + 1, ArrowUp: at - 1, Home: 0, End: -1 }[key];
    if (to != null) all.at(to % all.length)?.focus();
    return to != null;
  };
  return (
    // In a WebView on macOS a press takes the focus away before it's a click, and the menu would be gone.
    <div className="menu" onMouseDown={(e) => e.preventDefault()} onBlur={(e) => !e.currentTarget.contains(e.relatedTarget) && setOpen(false)}>
      <button
        type="button"
        ref={button}
        className="round"
        aria-label={`More for ${name}`}
        aria-haspopup="menu"
        aria-expanded={open}
        aria-controls={open ? id : undefined}
        onClick={() => (open ? close() : setOpen(true))}
        onKeyDown={(e) => {
          if (e.key !== "ArrowDown") return;
          e.preventDefault();
          setOpen(true);
        }}
      >
        <Icon name="more" />
      </button>
      {open && (
        <div
          id={id}
          ref={list}
          role="menu"
          aria-label={name}
          onKeyDown={(e) => {
            if (e.key === "Tab") return setOpen(false);
            if (e.key === "Escape") close();
            else if (!move(e.key)) return;
            e.preventDefault();
          }}
        >
          {items.map(([words, choose]) => (
            <button
              type="button"
              role="menuitem"
              tabIndex={-1}
              key={words}
              onClick={() => {
                close();
                choose();
              }}
            >
              {words}
            </button>
          ))}
        </div>
      )}
    </div>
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
