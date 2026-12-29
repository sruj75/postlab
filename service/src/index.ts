// Mailboxes for connecting (spec/SPEC-connections.md). A person's PostLab fetches what others left
// for it while it was off: sealed, so nobody here can read it or make it up.
//
//   PUT    /v1/mailboxes/{id}             what may come in: requests with this link, messages with these stamps
//   GET    /v1/mailboxes/{id}             what's waiting
//   DELETE /v1/mailboxes/{id}?through=N   fetched, up to and with number N
//   POST   /v1/mailboxes/{id}             leave something, with the link or a stamp
//   GET    /connect                       the page behind a link
//
// The first three are signed with the key that the ID is the public half of.
import { DurableObject } from "cloudflare:workers";
import { page } from "./page";

const DAY_MS = 24 * 3600_000;
/** A message waits this long. */
const WAITS_MS = 30 * DAY_MS;
/** A mailbox nobody has opened for this long is gone. PostLab makes it again if it comes back. */
const FORGOTTEN_MS = 90 * DAY_MS;
/** How far a Mac's clock may be off. */
const SKEW_S = 300;
const MOST_BYTES = 4096;
const MOST_REQUESTS = 100;
const MOST_MESSAGES = 100;
/** So one connection can't keep the others out. */
const MOST_PER_STAMP = 10;
/** 50 connections and 50 requests of one's own at the very most, and some of one's other Macs. */
const MOST_STAMPS = 120;

type Rules = { link: string; stamps: string[] };
type Answer = { status: number; body?: unknown };

const error = (status: number, code: string): Answer => ({ status, body: { error: code } });
const answer = ({ status, body }: Answer) => (body === undefined ? new Response(null, { status }) : Response.json(body, { status }));
const hex = (bytes: ArrayBuffer) => Array.from(new Uint8Array(bytes), (byte) => byte.toString(16).padStart(2, "0")).join("");
const sha256 = async (data: string | ArrayBuffer) => hex(await crypto.subtle.digest("SHA-256", typeof data === "string" ? new TextEncoder().encode(data) : data));

export class Mailbox extends DurableObject<Env> {
  private readonly sql = this.ctx.storage.sql;

  /** Only its owner makes one, so asking for others leaves nothing behind. */
  private exists(): boolean {
    return this.sql.exec("SELECT 1 FROM sqlite_master WHERE name = 'rules'").toArray().length > 0;
  }

  async rules({ link, stamps }: Rules): Promise<Answer> {
    this.sql.exec("CREATE TABLE IF NOT EXISTS rules (link TEXT NOT NULL, opened INTEGER NOT NULL)");
    this.sql.exec("CREATE TABLE IF NOT EXISTS stamps (stamp TEXT PRIMARY KEY)");
    this.sql.exec("CREATE TABLE IF NOT EXISTS messages (id INTEGER PRIMARY KEY AUTOINCREMENT, pass TEXT NOT NULL, sealed BLOB NOT NULL, arrived INTEGER NOT NULL)");
    this.sql.exec("DELETE FROM rules");
    this.sql.exec("INSERT INTO rules VALUES (?, ?)", link, Date.now());
    this.sql.exec("DELETE FROM stamps");
    for (const stamp of stamps) this.sql.exec("INSERT OR IGNORE INTO stamps VALUES (?)", stamp);
    // Whoever may not write any more isn't heard any more either.
    this.sql.exec("DELETE FROM messages WHERE pass != ? AND pass NOT IN (SELECT stamp FROM stamps)", link);
    if ((await this.ctx.storage.getAlarm()) === null) await this.ctx.storage.setAlarm(Date.now() + DAY_MS);
    return { status: 204 };
  }

  waiting(): Answer {
    if (!this.exists()) return error(404, "no_mailbox");
    const now = Date.now();
    // Once a day is enough to know it's in use.
    this.sql.exec("UPDATE rules SET opened = ? WHERE opened < ?", now, now - DAY_MS);
    const rows = this.sql.exec<{ id: number; sealed: ArrayBuffer }>("SELECT id, sealed FROM messages WHERE arrived > ? ORDER BY id", now - WAITS_MS).toArray();
    return { status: 200, body: { messages: rows.map(({ id, sealed }) => ({ id, sealed: btoa(String.fromCharCode(...new Uint8Array(sealed))) })) } };
  }

  fetched(through: number): Answer {
    if (!this.exists()) return error(404, "no_mailbox");
    this.sql.exec("DELETE FROM messages WHERE id <= ?", through);
    return { status: 204 };
  }

  leave(pass: string, sealed: ArrayBuffer): Answer {
    // The same answer whether there's no mailbox or the pass has ended.
    if (!this.exists()) return error(403, "ended");
    const { link } = this.sql.exec<{ link: string }>("SELECT link FROM rules").one();
    const asks = pass === link;
    if (!asks && !this.sql.exec("SELECT 1 FROM stamps WHERE stamp = ?", pass).toArray().length) return error(403, "ended");
    const count = (where: string, ...with_: string[]) => this.sql.exec<{ n: number }>(`SELECT count(*) AS n FROM messages WHERE ${where}`, ...with_).one().n;
    const full = asks ? count("pass = ?", link) >= MOST_REQUESTS : count("pass = ?", pass) >= MOST_PER_STAMP || count("pass != ?", link) >= MOST_MESSAGES;
    if (full) return error(429, "full");
    this.sql.exec("INSERT INTO messages (pass, sealed, arrived) VALUES (?, ?, ?)", pass, sealed, Date.now());
    return { status: 204 };
  }

  async alarm(): Promise<void> {
    if (!this.exists()) return;
    const now = Date.now();
    this.sql.exec("DELETE FROM messages WHERE arrived <= ?", now - WAITS_MS);
    if (this.sql.exec<{ opened: number }>("SELECT opened FROM rules").one().opened < now - FORGOTTEN_MS) return void (await this.ctx.storage.deleteAll());
    await this.ctx.storage.setAlarm(now + DAY_MS);
  }
}

/** Exactly what PostLab sends: hashes, so nobody here could leave a message themselves. */
function rules(text: string): Rules | null {
  let given: unknown;
  try {
    given = JSON.parse(text);
  } catch {
    return null;
  }
  if (typeof given !== "object" || given === null || Object.keys(given).length !== 2) return null;
  const { link, stamps } = given as Record<string, unknown>;
  const hash = (value: unknown): value is string => typeof value === "string" && /^[0-9a-f]{64}$/.test(value);
  if (!hash(link) || !Array.isArray(stamps) || stamps.length > MOST_STAMPS || !stamps.every(hash)) return null;
  return { link, stamps };
}

const fromBase64 = (text: string) => Uint8Array.from(atob(text.replaceAll("-", "+").replaceAll("_", "/")), (c) => c.charCodeAt(0));

/** Signed by the mailbox's owner just now, for exactly this request. */
async function byOwner(id: string, request: Request, path: string, body: ArrayBuffer): Promise<boolean> {
  const [, time, signature] = /^PostLab (\d{1,12})\.([\w-]{86})$/.exec(request.headers.get("authorization") ?? "") ?? [];
  if (!time || !signature || Math.abs(Date.now() / 1000 - Number(time)) > SKEW_S) return false;
  const text = `PostLab mailbox 1\n${request.method} ${path} ${time} ${await sha256(body)}`;
  try {
    const raw = Uint8Array.from(id.match(/../g) ?? [], (pair) => parseInt(pair, 16));
    const key = await crypto.subtle.importKey("raw", raw, { name: "Ed25519" }, false, ["verify"]);
    return await crypto.subtle.verify("Ed25519", key, fromBase64(signature), new TextEncoder().encode(text));
  } catch {
    return false; // not an ID, or not a signature
  }
}

async function handle(request: Request, env: Env): Promise<Response> {
  const { pathname, search, searchParams } = new URL(request.url);
  if (pathname === "/connect" && request.method === "GET") return page();
  const id = /^\/v1\/mailboxes\/([0-9a-f]{64})$/.exec(pathname)?.[1];
  if (!id) return answer(error(404, "not_found"));
  if (!["GET", "PUT", "POST", "DELETE"].includes(request.method)) return answer(error(405, "not_allowed"));
  if (request.method === "PUT" || request.method === "POST") {
    const { success } = await env.WRITES.limit({ key: request.headers.get("cf-connecting-ip") ?? "" });
    if (!success) return answer(error(429, "too_many"));
    const size = Number(request.headers.get("content-length") ?? NaN);
    // The rules are hashes, about 70 bytes each.
    if (!(size > 0 && size <= (request.method === "POST" ? MOST_BYTES : 2 * MOST_BYTES + 1024))) return answer(error(413, "too_large"));
  }
  const body = await request.arrayBuffer();
  const mailbox = env.MAILBOXES.getByName(id);
  if (request.method === "POST") {
    const pass = /^Bearer ([\w-]{43})$/.exec(request.headers.get("authorization") ?? "")?.[1];
    return answer(pass ? await mailbox.leave(await sha256(pass), body) : error(401, "unauthorized"));
  }
  if (!(await byOwner(id, request, pathname + search, body))) return answer(error(401, "unauthorized"));
  if (request.method === "GET") return answer(await mailbox.waiting());
  if (request.method === "DELETE") {
    const through = searchParams.get("through") ?? "";
    return answer(/^\d{1,15}$/.test(through) ? await mailbox.fetched(Number(through)) : error(422, "invalid"));
  }
  const given = rules(new TextDecoder().decode(body));
  return answer(given ? await mailbox.rules(given) : error(422, "invalid"));
}

export default { fetch: handle } satisfies ExportedHandler<Env>;
