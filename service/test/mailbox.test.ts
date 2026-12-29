import { env, exports } from "cloudflare:workers";
import { runDurableObjectAlarm, runInDurableObject } from "cloudflare:test";
import { expect, test } from "vitest";

const DAY = 24 * 3600_000;
const secret = () => btoa(String.fromCharCode(...crypto.getRandomValues(new Uint8Array(32)))).replaceAll("+", "-").replaceAll("/", "_").replace("=", "");
const hex = (bytes: ArrayBuffer) => Array.from(new Uint8Array(bytes), (b) => b.toString(16).padStart(2, "0")).join("");
const encode = (text: string) => new TextEncoder().encode(text);
const hash = async (data: string) => hex(await crypto.subtle.digest("SHA-256", encode(data)));

let callers = 0;
const fetch = (path: string, init: RequestInit & { headers?: Record<string, string> } = {}) =>
  exports.default.fetch(`https://mail.test${path}`, { ...init, headers: { "cf-connecting-ip": `10.0.0.${callers++}`, ...init.headers } });

/** Somebody's PostLab, as far as the service meets it. */
async function owner() {
  const { publicKey, privateKey } = (await crypto.subtle.generateKey("Ed25519", true, ["sign", "verify"])) as CryptoKeyPair;
  const id = hex((await crypto.subtle.exportKey("raw", publicKey)) as ArrayBuffer);
  const link = secret();
  async function ask(method: string, { body, query = "", at = 0, to = id, signs = "" }: { body?: string; query?: string; at?: number; to?: string; signs?: string } = {}) {
    const [path, time] = [`/v1/mailboxes/${to}${query}`, Math.floor(Date.now() / 1000) + at];
    const text = signs || `PostLab mailbox 1\n${method} ${path} ${time} ${await hash(body ?? "")}`;
    const signature = btoa(String.fromCharCode(...new Uint8Array(await crypto.subtle.sign("Ed25519", privateKey, encode(text)))));
    const authorization = `PostLab ${time}.${signature.replaceAll("+", "-").replaceAll("/", "_").replaceAll("=", "")}`;
    return fetch(path, { method, body, headers: { authorization, ...(body !== undefined && { "content-length": String(body.length) }) } });
  }
  const rules = async (...stamps: string[]) => ask("PUT", { body: JSON.stringify({ link: await hash(link), stamps: await Promise.all(stamps.map(hash)) }) });
  const waiting = async () => {
    const { messages } = (await (await ask("GET")).json()) as { messages: { id: number; sealed: string }[] };
    return messages.map(({ id, sealed }) => ({ id, text: atob(sealed) }));
  };
  const stored = <T>(look: (sql: SqlStorage) => T) => runInDurableObject(env.MAILBOXES.getByName(id), (_: unknown, ctx: DurableObjectState) => look(ctx.storage.sql));
  return { id, link, ask, rules, waiting, stored };
}

const leave = (to: string, pass: string, text: string) =>
  fetch(`/v1/mailboxes/${to}`, { method: "POST", body: text, headers: { authorization: `Bearer ${pass}`, "content-length": String(text.length) } });

test("a request with the link and a message with a stamp are kept until fetched", async () => {
  const [you, stamp] = [await owner(), secret()];
  expect((await you.rules(stamp)).status).toBe(204);
  expect((await leave(you.id, you.link, "ask")).status).toBe(204);
  expect((await leave(you.id, stamp, "card\u00ff")).status).toBe(204);
  const first = await you.waiting();
  expect(first.map((m) => m.text)).toEqual(["ask", "card\u00c3\u00bf"]);
  expect(await you.waiting()).toEqual(first); // still there: they may not have arrived
  await leave(you.id, stamp, "late");
  expect((await you.ask("DELETE", { query: `?through=${first[1].id}` })).status).toBe(204);
  expect((await you.waiting()).map((m) => m.text)).toEqual(["late"]);
});

test("without the current link or a stamp nothing gets in, and it doesn't say why", async () => {
  const [you, stamp, nobody] = [await owner(), secret(), await owner()];
  await you.rules(stamp);
  const refused = await Promise.all([leave(you.id, secret(), "x"), leave(nobody.id, nobody.link, "x")]);
  expect(await Promise.all(refused.map(async (r) => [r.status, await r.text()]))).toEqual(Array(2).fill([403, '{"error":"ended"}']));
  await leave(you.id, stamp, "from a connection that ends");
  await leave(you.id, you.link, "ask");
  await you.rules(); // disconnected
  expect((await leave(you.id, stamp, "x")).status).toBe(403);
  expect((await you.waiting()).map((m) => m.text)).toEqual(["ask"]);
  await you.ask("PUT", { body: JSON.stringify({ link: await hash("another"), stamps: [] }) }); // New link
  expect((await leave(you.id, you.link, "x")).status).toBe(403);
  expect(await you.waiting()).toEqual([]);
});

test("only its owner can open, empty or change a mailbox", async () => {
  const [you, other] = [await owner(), await owner()];
  await you.rules();
  await leave(you.id, you.link, "ask");
  for (const [method, more] of [["GET", {}], ["DELETE", { query: "?through=99" }], ["PUT", { body: "{}" }]] as const) {
    expect((await other.ask(method, { to: you.id, ...more })).status, method).toBe(401);
    expect((await you.ask(method, { at: -301, ...more })).status, `${method}, old`).toBe(401);
    expect((await you.ask(method, { at: 301, ...more })).status, `${method}, early`).toBe(401);
    expect((await fetch(`/v1/mailboxes/${you.id}`, { method, body: method === "PUT" ? "{}" : undefined, headers: { "content-length": "2" } })).status).toBe(401);
  }
  const time = Math.floor(Date.now() / 1000); // signed for reading isn't signed for emptying
  expect((await you.ask("DELETE", { query: "?through=99", signs: `PostLab mailbox 1\nGET /v1/mailboxes/${you.id} ${time} ${await hash("")}` })).status).toBe(401);
  expect(await you.waiting()).toHaveLength(1);
});

test("strangers can't fill it for connections, nor one connection for the others", async () => {
  const [you, loud, quiet] = [await owner(), secret(), secret()];
  await you.rules(loud, quiet);
  const statuses = async (pass: string, times: number) => (await Promise.all(Array.from({ length: times }, () => leave(you.id, pass, "x")))).map((r) => r.status);
  expect((await statuses(you.link, 101)).filter((s) => s === 429)).toHaveLength(1);
  expect((await statuses(loud, 11)).filter((s) => s === 429)).toHaveLength(1);
  expect((await leave(you.id, quiet, "x")).status).toBe(204);
  expect(await you.waiting()).toHaveLength(111);
});

test("a message waits 30 days, and a mailbox nobody opens is gone after 90", async () => {
  const you = await owner();
  await you.rules();
  await leave(you.id, you.link, "old");
  await leave(you.id, you.link, "new");
  await you.stored((sql) => void sql.exec("UPDATE messages SET arrived = arrived - ? WHERE id = 1", 30 * DAY));
  expect((await you.waiting()).map((m) => m.text)).toEqual(["new"]);
  const box = env.MAILBOXES.getByName(you.id);
  expect(await runDurableObjectAlarm(box)).toBe(true);
  expect(await you.stored((sql) => sql.exec("SELECT count(*) AS n FROM messages").one().n)).toBe(1);
  await you.stored((sql) => void sql.exec("UPDATE rules SET opened = opened - ?", 91 * DAY));
  expect(await runDurableObjectAlarm(box)).toBe(true); // it was set again
  expect((await you.ask("GET")).status).toBe(404);
  expect(await runDurableObjectAlarm(box)).toBe(false);
  expect((await you.rules()).status).toBe(204); // and comes back
  expect(await you.waiting()).toEqual([]);
});

test("asking for a mailbox that isn't there leaves nothing behind", async () => {
  const nobody = await owner();
  await leave(nobody.id, secret(), "x");
  expect((await nobody.ask("GET")).status).toBe(404);
  expect((await nobody.ask("DELETE", { query: "?through=1" })).status).toBe(404);
  expect(await nobody.stored((sql) => sql.exec("SELECT name FROM sqlite_master WHERE name NOT LIKE '\\_%' ESCAPE '\\'").toArray())).toEqual([]);
});

test("anything that isn't exactly in order is refused", async () => {
  const you = await owner();
  const good = { link: "a".repeat(64), stamps: [] };
  for (const body of ["{", "null", "[]", JSON.stringify({ ...good, name: "Asha" }), JSON.stringify({ ...good, link: 5 }), JSON.stringify({ ...good, stamps: ["x"] }), JSON.stringify({ ...good, stamps: Array(121).fill("a".repeat(64)) })])
    expect((await you.ask("PUT", { body })).status, body.slice(0, 80)).toBe(422);
  await you.rules(...Array.from({ length: 120 }, secret));
  expect((await leave(you.id, you.link, "x".repeat(4096))).status).toBe(204);
  expect((await leave(you.id, you.link, "x".repeat(4097))).status).toBe(413);
  expect((await leave(you.id, "short", "x")).status).toBe(401);
  expect((await you.ask("DELETE", { query: "?through=all" })).status).toBe(422);
  expect((await fetch("/v1/mailboxes/ABC")).status).toBe(404);
  expect((await you.ask("PATCH")).status).toBe(405);
});

test("one address can't write without end", async () => {
  const you = await owner();
  const once = () => fetch(`/v1/mailboxes/${you.id}`, { method: "POST", body: "x", headers: { "cf-connecting-ip": "10.9.9.9", authorization: `Bearer ${secret()}`, "content-length": "1" } });
  const statuses = [];
  for (let n = 0; n < 61; n++) statuses.push((await once()).status);
  expect(statuses.slice(0, 60)).not.toContain(429);
  expect(statuses[60]).toBe(429);
});

test("what's stored says nothing about who wrote, and holds no pass", async () => {
  const [you, stamp] = [await owner(), secret()];
  await you.rules(stamp);
  await leave(you.id, stamp, "sealed");
  const all = JSON.stringify(await you.stored((sql) => [...sql.exec("SELECT * FROM rules").toArray(), ...sql.exec("SELECT * FROM stamps").toArray(), ...sql.exec("SELECT id, pass, arrived FROM messages").toArray()]));
  expect(all).toContain(await hash(stamp));
  expect(all.includes(stamp) || all.includes(you.link) || all.includes("10.0.0.")).toBe(false);
});

test("the page may contact nothing, and is the same whoever's link it is", async () => {
  const page = await fetch("/connect");
  const policy = page.headers.get("content-security-policy") ?? "";
  expect(policy).toMatch(/^default-src 'none'; script-src 'sha256-[^']+'; style-src 'sha256-[^']+';/);
  expect(policy).not.toMatch(/connect-src|img-src|unsafe|https?:/);
  expect(page.headers.get("referrer-policy")).toBe("no-referrer");
  const html = await page.text();
  expect(html).toContain("postlab://connect#");
  expect(html).not.toMatch(/fetch\(|XMLHttp|sendBeacon|<img|innerHTML/);
});
