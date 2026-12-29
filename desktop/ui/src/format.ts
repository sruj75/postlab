export const loss = (value: number) => value.toFixed(2);
export const gb = (value: number) => `${Number(value.toFixed(1))} GB`;

/** 1:28, or 1:02:09. */
export function clock(seconds: number) {
  const s = Math.max(0, Math.round(seconds));
  const pad = (n: number) => String(n).padStart(2, "0");
  const minutes = Math.floor(s / 60);
  return minutes < 60
    ? `${minutes}:${pad(s % 60)}`
    : `${Math.floor(minutes / 60)}:${pad(minutes % 60)}:${pad(s % 60)}`;
}

/** "about 2 min": an estimate, so no seconds once it's minutes. */
export function roughly(seconds: number) {
  if (seconds < 90) return `${Math.max(1, Math.round(seconds))} s`;
  if (seconds < 5400) return `${Math.round(seconds / 60)} min`;
  return `${(seconds / 3600).toFixed(1)} h`;
}

export function ago(from: number, now: number) {
  const seconds = Math.max(0, (now - from) / 1000);
  return seconds < 5 ? "just now" : `${roughly(seconds)} ago`;
}

/** After "Last seen": today it's how long ago, and later the day. */
export const lastSeen = (at: number, now: number) => (now - at < 864e5 ? ago(at, now) : date(at));

const day = new Intl.DateTimeFormat(undefined, { dateStyle: "medium" });
const dayAndTime = new Intl.DateTimeFormat(undefined, { dateStyle: "medium", timeStyle: "short" });
const time = new Intl.DateTimeFormat(undefined, { timeStyle: "short" });
/** Today it's the time, and later the day. */
export const since = (at: number, now: number) => (new Date(at).toDateString() === new Date(now).toDateString() ? time : day).format(at);
/** Rounded up, so a new link for a week has 7 days. */
export function left(until: number, now: number) {
  const hours = Math.max(1, Math.ceil((until - now) / 36e5));
  const [n, unit] = hours > 24 ? [Math.ceil(hours / 24), "day"] : [hours, "hour"];
  return `${n} ${unit}${n === 1 ? "" : "s"} left`;
}
export const date = (ms: number) => day.format(ms);
export const dateTime = (ms: number) => dayAndTime.format(ms);

/** What the script calls itself; otherwise the data it learns from. */
export const nameOf = (job: { name: string | null; dataset: string }) => job.name || job.dataset || "Unnamed run";

/** 7f3a…c91e */
export const shortId = (id: string) => (id.length > 12 ? `${id.slice(0, 4)}…${id.slice(-4)}` : id);

/** 1e-4 as people write it. */
export const rate = (value: number) => value.toExponential().replace("+", "");
