import { env, exports } from "cloudflare:workers";
import { runInDurableObject } from "cloudflare:test";
import { beforeEach, expect, test, vi } from "vitest";

const token = (letter: string) => letter.repeat(43);
const mac = (letter: string, change = {}) => ({ endpoint_id: letter.repeat(64), key: `key-${letter}-0123456789abcdef`, version: "0.5.0", ...change });

function ask(method: string, who: string, body?: unknown, path = "/v1/macs") {
  const text = typeof body === "string" ? body : JSON.stringify(body);
  return exports.default.fetch(`https://list.test${path}`, {
    method,
    headers: { authorization: `Bearer ${token(who)}`, ...(body !== undefined && { "content-length": String(text.length) }) },
    body: body === undefined ? undefined : text,
  });
}
const listed = async (who: string) => ((await (await ask("GET", who)).json()) as { macs: { endpoint_id: string }[] }).macs;
const stored = <T>(look: (sql: SqlStorage) => T) => runInDurableObject(env.LIST.getByName("macs"), (_: unknown, ctx: DurableObjectState) => look(ctx.storage.sql));

beforeEach(async () => {
  vi.useRealTimers();
  env.NEW_MACS = "open" as never;
  await ask("GET", "z");
  await stored((sql) => void sql.exec("DELETE FROM macs"));
});

test("a Mac that takes jobs is on everyone else's list, and gone when it stops", async () => {
  expect((await ask("PUT", "a", mac("a"))).status).toBe(204);
  expect(await listed("b")).toEqual([mac("a")]);
  expect(await listed("a")).toEqual([]); // never its own
  expect((await ask("DELETE", "a")).status).toBe(204);
  expect(await listed("b")).toEqual([]);
  expect(await stored((sql) => sql.exec("SELECT key FROM macs WHERE key IS NOT NULL").toArray())).toEqual([]);
});

test("a new key replaces the old one", async () => {
  await ask("PUT", "a", mac("a"));
  await ask("PUT", "a", mac("a", { key: "another-key-0123456789" }));
  expect(await listed("b")).toEqual([mac("a", { key: "another-key-0123456789" })]);
});

test("three minutes without a sign of life, and it's off the list", async () => {
  await ask("PUT", "a", mac("a"));
  await ask("PUT", "b", mac("b"));
  await stored((sql) => void sql.exec("UPDATE macs SET heard = heard - 181000 WHERE endpoint_id = ?", mac("a").endpoint_id));
  expect((await listed("c")).map((m) => m.endpoint_id)).toEqual([mac("b").endpoint_id]);
  await ask("PUT", "a", mac("a"));
  expect(await listed("c")).toHaveLength(2);
});

test("nobody can take another Mac's place or remove it", async () => {
  await ask("PUT", "a", mac("a"));
  expect((await ask("PUT", "b", mac("a", { key: "my-own-key-0123456789" }))).status).toBe(409);
  await ask("DELETE", "b");
  expect(await listed("c")).toEqual([mac("a")]);
});

test("closed: Macs it knows carry on, new ones are turned away and see nothing", async () => {
  await ask("PUT", "a", mac("a"));
  await listed("b"); // only looked, and is known too
  env.NEW_MACS = "closed" as never;
  expect((await ask("PUT", "a", mac("a"))).status).toBe(204);
  expect(await listed("b")).toEqual([mac("a")]);
  for (const [method, body] of [["GET"], ["PUT", mac("c")], ["DELETE"]] as const) {
    const refused = await ask(method, "c", body);
    expect([refused.status, await refused.json()]).toEqual([403, { error: "closed" }]);
  }
});

test("it holds a limited number of Macs, and forgets the ones long gone first", async () => {
  await stored((sql) => {
    for (let i = 0; i < 200; i++) sql.exec("INSERT INTO macs (mac, heard) VALUES (?, ?)", `m${i}`, Date.now());
  });
  expect((await ask("GET", "a")).status).toBe(503);
  await stored((sql) => void sql.exec("UPDATE macs SET heard = 0 WHERE mac = 'm1'"));
  expect((await ask("GET", "a")).status).toBe(200);
});

test("anything that isn't exactly an entry is refused", async () => {
  const bad = ["{", "null", "[]", {}, mac("a", { name: "Asha" }), mac("a", { key: "short" }), mac("a", { key: 5 }), mac("a", { endpoint_id: "A".repeat(64) }), mac("a", { version: "<b>" })];
  for (const body of bad) expect((await ask("PUT", "a", body)).status, JSON.stringify(body)).toBe(422);
  expect((await ask("PUT", "a", "x".repeat(1025))).status).toBe(413);
  expect(await listed("b")).toEqual([]);
});

test("no token, another path or another method gets nothing", async () => {
  expect((await exports.default.fetch("https://list.test/v1/macs")).status).toBe(401);
  expect((await ask("GET", "a", undefined, "/")).status).toBe(404);
  expect((await ask("POST", "a", mac("a"))).status).toBe(405);
});

test("a token isn't stored, only its hash", async () => {
  await ask("PUT", "q", mac("a"));
  const all = JSON.stringify(await stored((sql) => sql.exec("SELECT * FROM macs").toArray()));
  expect(all).toContain(mac("a").endpoint_id);
  expect(all).not.toContain(token("q"));
});
