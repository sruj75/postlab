// Which Macs take jobs right now (spec/SPEC-group.md). It never hears about a job.
//
//   PUT    /v1/macs   "I'm here, and take jobs": every minute
//   GET    /v1/macs   the others that do
//   DELETE /v1/macs   "I don't any more"
//
// Each Mac has a random token of its own, which is all that says who it is.
import { DurableObject } from "cloudflare:workers";

/** Without a sign of life for this long, a Mac is off the list. */
const FRESH_MS = 3 * 60_000;
/** A Mac that hasn't been heard of for this long makes room for others. */
const FORGOTTEN_MS = 90 * 24 * 3600_000;
const MOST_MACS = 200;
const MOST_BYTES = 1024;

type Entry = { endpoint_id: string; key: string; version: string };
type Answer = { status: number; body?: unknown };

const error = (status: number, code: string): Answer => ({ status, body: { error: code } });
const answer = ({ status, body }: Answer) => (body === undefined ? new Response(null, { status }) : Response.json(body, { status }));

/** Only these three fields, each exactly as PostLab makes it. */
function entry(text: string): Entry | null {
  let given: unknown;
  try {
    given = JSON.parse(text);
  } catch {
    return null;
  }
  if (typeof given !== "object" || given === null || Object.keys(given).length !== 3) return null;
  const { endpoint_id, key, version } = given as Record<string, unknown>;
  const matches = (value: unknown, pattern: RegExp): value is string => typeof value === "string" && pattern.test(value);
  if (!matches(endpoint_id, /^[0-9a-f]{64}$/) || !matches(key, /^[\w-]{16,128}$/) || !matches(version, /^\d{1,4}(\.\d{1,4}){2}$/)) return null;
  return { endpoint_id, key, version };
}

export class MacList extends DurableObject<Env> {
  constructor(ctx: DurableObjectState, env: Env) {
    super(ctx, env);
    // `mac` is a hash of its token. A Mac that takes no jobs has no entry, but stays known.
    ctx.storage.sql.exec(
      "CREATE TABLE IF NOT EXISTS macs (mac TEXT PRIMARY KEY, heard INTEGER NOT NULL, endpoint_id TEXT UNIQUE, key TEXT, version TEXT, listed INTEGER NOT NULL DEFAULT 0)",
    );
  }

  handle(method: string, mac: string, given: Entry | null): Answer {
    const { sql } = this.ctx.storage;
    const now = Date.now();
    const known = sql.exec("SELECT heard FROM macs WHERE mac = ?", mac).toArray().length > 0;
    if (!known) {
      if (this.env.NEW_MACS !== "open") return error(403, "closed");
      sql.exec("DELETE FROM macs WHERE heard < ?", now - FORGOTTEN_MS);
      if (sql.exec<{ n: number }>("SELECT count(*) AS n FROM macs").one().n >= MOST_MACS) return error(503, "full");
      sql.exec("INSERT INTO macs (mac, heard) VALUES (?, ?)", mac, now);
    }
    if (method === "DELETE") {
      sql.exec("UPDATE macs SET listed = 0, key = NULL WHERE mac = ?", mac);
      return { status: 204 };
    }
    if (given) {
      // Nobody else can put their own key beside a Mac's ID.
      if (sql.exec("SELECT 1 FROM macs WHERE endpoint_id = ? AND mac != ?", given.endpoint_id, mac).toArray().length) return error(409, "taken");
      sql.exec("UPDATE macs SET heard = ?, listed = 1, endpoint_id = ?, key = ?, version = ? WHERE mac = ?", now, given.endpoint_id, given.key, given.version, mac);
      return { status: 204 };
    }
    const macs = sql.exec<Entry>("SELECT endpoint_id, key, version FROM macs WHERE listed = 1 AND heard > ? AND mac != ? ORDER BY endpoint_id", now - FRESH_MS, mac);
    return { status: 200, body: { macs: macs.toArray() } };
  }
}

export default {
  async fetch(request, env): Promise<Response> {
    if (new URL(request.url).pathname !== "/v1/macs") return answer(error(404, "not_found"));
    if (!["GET", "PUT", "DELETE"].includes(request.method)) return answer(error(405, "not_allowed"));
    const token = /^Bearer ([\w-]{32,128})$/.exec(request.headers.get("authorization") ?? "")?.[1];
    if (!token) return answer(error(401, "unauthorized"));
    let given: Entry | null = null;
    if (request.method === "PUT") {
      const size = Number(request.headers.get("content-length") ?? NaN);
      if (!(size <= MOST_BYTES)) return answer(error(413, "too_large"));
      given = entry(await request.text());
      if (!given) return answer(error(422, "invalid"));
    }
    const hash = new Uint8Array(await crypto.subtle.digest("SHA-256", new TextEncoder().encode(token)));
    const mac = Array.from(hash, (byte) => byte.toString(16).padStart(2, "0")).join("");
    return answer(await env.LIST.getByName("macs").handle(request.method, mac, given));
  },
} satisfies ExportedHandler<Env>;
