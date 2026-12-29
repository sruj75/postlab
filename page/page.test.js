import assert from "node:assert/strict";
import { createHash } from "node:crypto";
import { readFileSync } from "node:fs";
import { test } from "node:test";
import { JSDOM, VirtualConsole } from "jsdom";

const html = readFileSync(new URL("index.html", import.meta.url), "utf8");
const PAGE = "https://example.test/connect/";
const MAC = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 Version/26.0 Safari/605.1.15";
const PHONE = "Mozilla/5.0 (iPhone; CPU iPhone OS 26_0 like Mac OS X) AppleWebKit/605.1.15 Mobile/15E148 Safari/604.1";
const DAY = 864e5;

const link = (name = "Srujan Rao", kind = "1") => [kind, "A".repeat(43), "b".repeat(43), "c-_".repeat(14) + "d", Buffer.from(name).toString("base64url")].join(".");

/** The page as a browser with this in its storage shows it. */
function open(after, { agent = MAC, touch = 0, kept, now = Date.now(), share, noStorage = false } = {}) {
  const seen = { opened: [], copied: [], shared: [], asked: [] };
  const dom = new JSDOM(html, {
    url: PAGE + (after && `#${after}`),
    runScripts: "dangerously",
    virtualConsole: new VirtualConsole().on("jsdomError", (e) => assert.match(e.message, /Not implemented: navigation/)),
    beforeParse(window) {
      window.TextDecoder = TextDecoder; // jsdom has none
      Object.defineProperty(window.navigator, "userAgent", { value: agent });
      Object.defineProperty(window.navigator, "maxTouchPoints", { value: touch });
      Object.defineProperty(window.navigator, "clipboard", { value: { writeText: async (text) => void seen.copied.push(text) } });
      if (share) Object.defineProperty(window.navigator, "share", { value: async (what) => void seen.shared.push(what.url) });
      if (noStorage) Object.defineProperty(window, "localStorage", { get: () => { throw new Error("not allowed"); } });
      else if (kept) window.localStorage.setItem("postlab-invitation", kept);
      window.Date.now = () => now;
      window.addEventListener("click", (e) => { if (e.target.id === "open") seen.opened.push(e.target.href); });
    },
  });
  const $ = (id) => dom.window.document.getElementById(id);
  const shown = (id) => { for (let e = $(id); e; e = e.parentElement) if (e.hidden) return false; return true; };
  return { ...seen, $, shown, title: $("title").textContent, about: $("about").textContent, storage: noStorage ? null : dom.window.localStorage.getItem("postlab-invitation") };
}

test("on a Mac it says who invites, opens PostLab with the whole link, and downloads the file itself", () => {
  const page = open(link());
  assert.equal(page.title, "Srujan Rao invites you to connect");
  assert.equal(page.$("open").href, `postlab://connect#${link()}`);
  assert.match(page.$("download").href, /\/releases\/latest\/download\/PostLab\.dmg$/);
  assert.ok(page.shown("open") && page.shown("download") && !page.shown("copy"));
  assert.deepEqual(page.opened, []); // only when it's pressed
});

test("a name is only text, in any script", () => {
  for (const name of ["<img src=x onerror=alert(1)>", "सृजन 🏴‍☠️"]) assert.equal(open(link(name)).title, `${name} invites you to connect`);
});

test("a link for another Mac says whose it has to be", () => {
  const page = open(link("Srujan", "mac1"));
  assert.equal(page.title, "Make this one of Srujan's Macs?");
  assert.match(page.about, /Only if you made this link yourself/);
});

test("a link that isn't whole is said to be, and nothing is kept or can be opened", () => {
  const good = link();
  const bad = [good.slice(0, 100), good.slice(1), good.replace("1.", "2."), `${good}.x`, good.replace("AAA", "A A"), good.replace(/\.[^.]*$/, "."), good.replace(/\.[^.]*$/, ".____"), "javascript:alert(1)"];
  for (const text of bad) {
    const page = open(text);
    assert.equal(page.title, "This link isn't complete", text);
    assert.ok(!page.shown("open") && !page.shown("copy") && page.storage == null);
  }
  assert.equal(open("").title, "PostLab");
});

test("on a phone, a tablet or another computer it's sent to the Mac, and stays unused", async () => {
  const others = [{ agent: PHONE, touch: 5, share: true }, { agent: MAC, touch: 5, share: true }, { agent: "Mozilla/5.0 (Windows NT 10.0; Win64; x64) Chrome/140.0" }];
  for (const other of others) {
    const page = open(link(), other);
    assert.ok(page.shown("copy") && !page.shown("open") && page.storage == null);
    assert.equal(page.shown("send"), Boolean(other.share));
    page.$("copy").click();
    if (other.share) page.$("send").click();
    await new Promise(setImmediate);
    assert.deepEqual(page.copied, [`${PAGE}#${link()}`]);
    assert.deepEqual(page.shared, other.share ? [`${PAGE}#${link()}`] : []);
    assert.match(page.$("said").textContent, /Open it on your Mac/);
  }
});

test("PostLab's first start hands the invitation over once", () => {
  const { storage } = open(link());
  const first = open("first-start", { kept: storage });
  assert.deepEqual(first.opened, [`postlab://connect#${link()}`]);
  assert.equal(first.title, "Srujan Rao invites you to connect");
  assert.ok(first.shown("open") && !first.shown("get")); // if the browser asked and they said no
  assert.equal(first.storage, null);
});

test("it's kept for 7 days, and one for another Mac for 10 minutes", () => {
  for (const [kind, lasts] of [["1", 7 * DAY], ["mac1", 6e5]]) {
    const { storage } = open(link("Srujan", kind), { now: DAY });
    assert.equal(open("first-start", { kept: storage, now: DAY + lasts - 1 }).opened.length, 1);
    assert.equal(open("first-start", { kept: storage, now: DAY + lasts }).opened.length, 0);
  }
});

test("a first start without an invitation, or with nonsense, says so", () => {
  for (const kept of [undefined, "x", "null", '{"link":7,"until":1e15}', '{"link":"javascript:alert(1)","until":1e15}']) {
    const page = open("first-start", { kept });
    assert.equal(page.title, "PostLab is open");
    assert.ok(page.opened.length === 0 && !page.shown("open"));
  }
});

test("where nothing may be kept, the link works all the same", () => {
  assert.ok(open(link(), { noStorage: true }).shown("open"));
  assert.equal(open("first-start", { noStorage: true }).title, "PostLab is open");
});

test("it contacts nothing", () => {
  const [, policy] = html.match(/Content-Security-Policy" content="([^"]*)"/);
  const inside = (tag) => html.match(new RegExp(`<${tag}>([\\s\\S]*?)</${tag}>`))[1];
  const hash = (tag) => `'sha256-${createHash("sha256").update(inside(tag)).digest("base64")}'`;
  assert.equal(policy, `default-src 'none'; img-src data:; script-src ${hash("script")}; style-src ${hash("style")}; base-uri 'none'; form-action 'none'`);
  assert.doesNotMatch(html, /\bfetch\(|XMLHttp|sendBeacon|\bimport\b|WebSocket|<img|<iframe|src=/);
  assert.deepEqual(html.match(/https?:[^"\s]*/g), ["https://github.com/sruj75/postlab/releases/latest/download/PostLab.dmg"]);
});
