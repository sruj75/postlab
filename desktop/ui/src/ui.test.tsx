import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, test } from "vitest";
import { App } from "./App";
import type { View } from "./api";
import { ticks } from "./Curve";
import { clock, roughly, shortId } from "./format";
import { ModelText } from "./ModelText";
import { copyCommands, FIRST_MODEL, isReady, MODELS, proofOf, RECIPES, script } from "./recipes";
import { HTML, states } from "./states";

const draw = (view: View, advanced = false) => renderToStaticMarkup(<App view={{ ...view, app: { ...view.app, advanced } }} />);
/** The words on the page, as a reader sees them. */
const words = (html: string) =>
  html
    .replace(/<[^>]*>/g, " ")
    .replaceAll("&#x27;", "'")
    .replaceAll("&quot;", '"')
    .replaceAll("&lt;", "<")
    .replaceAll("&gt;", ">")
    .replaceAll("&amp;", "&")
    .replace(/\s+/g, " ");
const read = (name: string, advanced = false) => words(draw(states[name], advanced));
/** The buttons that can be pressed. */
const buttons = (name: string, advanced = false) =>
  [...draw(states[name], advanced).matchAll(/<button((?:"[^"]*"|[^>"])*)>(.*?)<\/button>/gs)].filter(([, attributes]) => !/ disabled=""/.test(attributes)).map(([, , inside]) => words(inside).trim());

describe.each(Object.keys(states))("%s", (name) => {
  test.each([false, true])("is drawn, advanced: %s", (advanced) => {
    const html = draw(states[name], advanced);
    expect(words(html)).not.toMatch(/undefined|NaN|\[object|null/);
    expect(html.match(/<h1/g)).toHaveLength(1);
  });

  test("shows text from files, hosts and models as text", () => {
    for (const html of [draw(states[name]), draw(states[name], true)]) {
      expect(html).not.toMatch(/<img|<script|<a |<iframe/i);
    }
  });
});

// Screen readers skip the name of an element that has no role of its own.
test("everything with a name has a role", () => {
  for (const name of Object.keys(states)) {
    expect(draw(states[name], true)).not.toMatch(/<(?:pre|div|span|p)\b(?![^>]* role=)[^>]* aria-label/);
  }
});

describe("what a model answers", () => {
  const answer = (text: string) => renderToStaticMarkup(<ModelText text={text} />);

  test("bold is drawn bold, without the asterisks", () => {
    expect(answer("1. **Choose a Cup:** any")).toBe('<p class="answer">1. <strong>Choose a Cup:</strong> any</p>');
  });
  test("line breaks stay", () => {
    expect(answer("To make tea:\n\n1. Boil\n   - water")).toBe('<p class="answer">To make tea:\n\n1. Boil\n   - water</p>');
  });
  test("links can't be clicked", () => {
    expect(answer("See [the map](https://example.com) and <https://example.org>")).toBe('<p class="answer">See the map and https://example.org</p>');
  });
  test("HTML shows as it was typed", () => {
    expect(words(answer(HTML)).trim()).toBe(HTML);
  });
  test("lone asterisks and unfinished marks stay", () => {
    expect(answer("2 * 3 * 4 and **so")).toBe('<p class="answer">2 * 3 * 4 and **so</p>');
  });
});

describe("Basic never hides", () => {
  test("a failure", () => expect(read("job failed")).toContain("The host Mac was unplugged."));
  test("that the job waits for the host", () => {
    expect(read("job waiting")).toContain("Once it's plugged in again, this carries on from step 50 by itself.");
    expect(buttons("job waiting")).toContain("Cancel");
  });
  test("that the job waits for the connection", () => {
    expect(read("job cut off")).toContain("Can't reach Asha's MacBook right now. This carries on by itself");
  });
  test("whether the friend's job is still working", () => {
    expect(read("share working")).toContain("No new steps for a while?");
    expect(read("share trained")).toContain("This Mac is free once your friend presses Finish");
    expect(read("share trained")).not.toContain("No new steps for a while?");
  });
  test("a way to stop", () => {
    expect(buttons("job running")).toContain("Cancel");
    expect(buttons("share working")).toContain("Stop job…");
    expect(buttons("self-test running")).toContain("Cancel");
  });
  test("that a host is still held", () => {
    expect(read("job done")).toContain("takes no other job, until you finish");
    expect(read("jobs")).toContain("Its data is still on Asha's MacBook");
    expect(buttons("connections")).toContain("Open job");
  });
  test("that settings from Advanced are in use", () => {
    expect(read("new job, custom")).toContain("unsloth/Other-bnb-4bit, 120 steps, batch 2, rate 5e-5, rank 16");
    expect(buttons("new job, custom")).toContain("Reset");
  });
  test("the memory slider's effect: bigger models are marked", () => {
    expect(read("new job")).toContain("Qwen 2.5 · 7B (needs about 8 GB: too big for every Mac online)");
  });
});

describe("Advanced adds", () => {
  test.each([
    ["job running", "412 tok/s"],
    ["job running", "Checkpoint at step 25"],
    ["job done", "s_1a2b3c"],
    ["start", "New key…"],
    ["connections", "endpoint 7f3a…c91e"],
    ["connections", "goes through a relay · 96 ms"],
    ["share working", "s_9f8e7d"],
    ["share on", "Memory for jobs: 75%"],
    ["share on", "home relay"],
    ["new job", "Only Asha's MacBook"],
  ])("%s: %s", (name, text) => {
    expect(read(name, true)).toContain(text);
    expect(read(name)).not.toContain(text);
  });
});

describe("what can be pressed", () => {
  test("Train only when nothing is missing", () => {
    expect(buttons("new job")).toContain("Train");
    expect(buttons("new job, bad dataset")).not.toContain("Train");
  });
  test("Try it and Finish only while the host has the job", () => {
    expect(buttons("job done")).toEqual(expect.arrayContaining(["Try it", "Finish and free the host…", "Save adapter…"]));
    expect(buttons("job can't finish")).not.toContain("Try it");
    expect(read("job finished")).not.toContain("Finish and free");
  });
  test("Update now, but never during a job", () => {
    expect(buttons("update ready")).toContain("Update now");
    expect(buttons("update waiting")).not.toContain("Update now");
    expect(read("update waiting")).toContain("when your friend's job on this Mac is over");
  });
  test("the first page wants a name, and sharing is on where it can be seen", () => {
    expect(draw(states.welcome)).toContain("As your friends know you");
    expect(buttons("welcome")).toEqual([""]);
    expect(draw(states.welcome)).toMatch(/aria-checked="true"[^>]*aria-label="Share this Mac"/);
  });
});

describe("the start page", () => {
  const code = (name: string) => RECIPES.find((r) => r.name === name)!;

  test("a recipe is ready only with a proof, and everything else says later", () => {
    const list = [...draw(states.start).matchAll(/<li><button[^>]*>(.*?)<\/button><\/li>/gs)].map(([, inside]) => words(inside).trim());
    expect(list).toEqual(RECIPES.map((r) => (isReady(r) ? r.title : `${r.title} later`)));
    expect(isReady(code("Chat"))).toBe(true);
    expect(isReady(code("Tools"))).toBe(false);
  });
  test("it says what a recipe is proven on, and with which model it isn't", () => {
    expect(read("start")).toContain("Proven on this model: 3 of 3 test runs");
    expect(proofOf(code("Chat"), "Qwen/Qwen3-32B")).toBe(0);
  });
  test("a recipe is described as in its own file", () => {
    for (const r of RECIPES) if (r.code) for (const text of [`class ${r.name}(Recipe)`, r.does, r.brings, r.code.needs]) expect(r.code.source).toContain(text);
  });
  test("your own data is the default, and the code can be opened in Basic too", () => {
    expect(read("start")).toContain('dataset="my-chats.jsonl",');
    expect(buttons("start")).toEqual(expect.arrayContaining(["Copy", "Try a sample", "Open the code", "No code: use the form…"]));
  });
  test("the code has the chosen model", () => {
    const other = "Qwen/Qwen3-1.7B";
    expect(script(code("Chat"), other, false)).toContain(`model="${other}"`);
    expect(copyCommands(code("Chat"), other)).toBe(`postlab recipes copy chat my_chat.py --model ${other}\npostlab start my_chat.py`);
    expect(copyCommands(code("Chat"), FIRST_MODEL)).not.toContain("--model");
    expect(MODELS.map((m) => m.name)).toContain(FIRST_MODEL);
  });
  test("why scripts can't connect", () => expect(read("start, scripts can't connect")).toContain("Another program uses the address"));
});

test("no outside brands", () => {
  for (const name of Object.keys(states)) for (const advanced of [false, true]) expect(read(name, advanced)).not.toMatch(/tinker|thinking machines|modal|dojo|cookbook|spindle/i);
  for (const r of RECIPES) expect(`${JSON.stringify(r)} ${script(r, FIRST_MODEL, true)}`).not.toMatch(/tinker|modal|dojo|cookbook|spindle/i);
});

test("the start page's own code keeps what it trained", () => {
  expect(draw(states["start"])).toContain("save_weights_for_sampler");
});

describe("a run's page", () => {
  test("no made-up total, percentage or time left when only the script knows", () => {
    for (const advanced of [false, true]) expect(read("run from code", advanced).replace(/\d+%<\/b>/g, "")).not.toMatch(/Time left|of \d+ Loss|Step 62 of/);
    expect(draw(states["run from code"])).not.toContain("%</span>");
    expect(read("run from code")).toContain("Only your script knows how many are left.");
    expect(read("run from a recipe")).toContain("Step 62 of 100");
    expect(read("run from a recipe")).toContain("about 54 s");
  });
  test("held-out loss is a line of its own, in words too", () => {
    expect(read("run from code")).toContain("Held-out examples are never trained on.");
    expect(draw(states["run from code"])).toMatch(/aria-label="Loss \d\.\d\d at step 1, \d\.\d\d at step 62\. Held-out loss 4\.60 at step 0, 1\.39 at step 60"/);
    expect(read("run done")).toContain("Your model is ready: held-out loss 4.60 → 1.39");
  });
  test("what has to stay open", () => {
    expect(read("run from a recipe")).toContain("This run needs this Mac");
    expect(read("run from code")).toContain("while PostLab and your script are open");
    expect(read("run cut off")).not.toContain("This run needs this Mac");
  });
  test("where it came from", () => {
    expect(read("run from code")).toContain("first run From your code");
    expect(read("run from a recipe")).toContain("Chat From a recipe");
  });
  test("where the time went, or that nobody knows", () => {
    expect(read("run from code", true)).toContain("Most of each step is waiting for your script.");
    expect(read("run from code", true)).toContain("Waiting for your script 57%");
    expect(read("run on an older Mac", true)).toContain("too old to say");
    expect(read("job running", true)).not.toContain("Where the time went"); // the form doesn't measure it
  });
  test("every number it has, the script's own too", () => {
    const text = read("run from code", true);
    for (const name of ["Learning rate", "Tokens per second", "Time per step", "Your script's own reward"]) expect(text).toContain(name);
    expect(read("run from a recipe", true)).toContain("Better answer likelier of the held-back pairs 75%");
  });
  test("Continue only for a recipe whose state is still there", () => {
    expect(buttons("run cut off")).toContain("Continue");
    expect(read("run cut off")).toContain("It can carry on from step 50");
    expect(buttons("run stopped")).toContain("Continue");
    expect(buttons("run that can't carry on")).not.toContain("Continue");
    expect(read("run that can't carry on")).toContain("its saved state is gone");
  });
  test("a run that saved nothing has no model to show", () => {
    expect(read("run done, nothing saved")).toContain("The run is over");
    expect(read("run done, nothing saved")).not.toContain("Your model is ready");
  });
  test("saved states have a path to copy", () => {
    expect(buttons("run from code", true).filter((b) => b === "Copy path")).toHaveLength(2);
    expect(read("run from code", true)).toContain("to ask, not to train on from");
  });
});

test("the list says how far each run is, and which are from your code", () => {
  expect(read("jobs")).toMatch(/first run From your code · .* Running Step 12, loss 1\.94/);
});

describe("connections", () => {
  test("no codes or keys, and it's said who can see what", () => {
    for (const name of ["new job", "new job, nothing yet", "no connections", "connections", "share on"]) expect(read(name)).not.toMatch(/pair|\bcode\b|\bkey\b/i);
    expect(read("new job")).toContain("that Mac's owner could read them");
    expect(read("connections")).toContain("The owner of a Mac that works on your run could read your examples.");
    expect(read("share on")).toContain("Your 2 connections can use this Mac, one run at a time, while it's plugged in. They can't run programs or see your files.");
  });
  test("before anybody is connected there's only the link, whole, and a place for theirs", () => {
    const page = read("no connections");
    expect(page).toContain("https://connect.example/connect#1.");
    expect(page).toContain("nobody is connected until you accept");
    expect(page).not.toContain("0 connections");
    expect(buttons("no connections")).toEqual(expect.arrayContaining(["Copy link", "New link…", "Connect with a link…"]));
  });
  test("a request says what a yes means and has the number to compare", () => {
    const page = read("connections");
    expect(page).toContain("Chen wants to connect You could then use each other's Macs while they're idle.");
    expect(page).toContain("Yours is 482 913");
    expect(buttons("connections")).toEqual(expect.arrayContaining(["Accept", "Decline"]));
    expect(draw(states.connections)).toContain('aria-label="Accept Chen"');
  });
  test("a request shows in the sidebar", () => {
    expect(read("connections")).toContain("Connections 1 new");
    expect(read("no connections")).not.toContain("new Share");
  });
  test("everybody's Macs, how they're reached and when they were there", () => {
    const page = read("connections");
    expect(page).toContain("2 connections · 1 idle Mac for your runs right now");
    expect(page).toContain("Apple M1 Pro, 16 GB Direct · 18 ms");
    expect(page).toContain("Apple M4, 24 GB Slower: it goes through a relay");
    expect(page).toMatch(/Apple M2 Max, 64 GB Last seen/);
    expect(read("connections, all busy")).toContain("1 connection · no idle Mac right now");
  });
  test("whom I asked, with the same number, and when their link had ended", () => {
    expect(read("connections")).toContain("If Dina wonders whether it's you, your number is 071 204");
    expect(read("connections")).toContain("link had ended, so they never saw that you asked");
  });
  test("a link opened anywhere asks first, and for a name if there's none", () => {
    expect(read("link opened")).toContain("Connect with Farid? If Farid accepts, you can use each other's Macs");
    expect(buttons("link opened")).toContain("Ask to connect");
    expect(read("link opened, no name")).toContain("Your name");
    expect(buttons("link opened, no name")).not.toContain("Ask to connect");
    expect(read("link opened, no good")).toContain("This isn't a whole PostLab link.");
    expect(buttons("link opened, no good")).not.toContain("Ask to connect");
    expect(read("welcome, by a link")).toContain("PostLab asks whether to connect with Farid");
  });
  test("a Mac from before connections asks for a name first", () => {
    expect(read("no connections, no name")).toContain("Nobody else can use this Mac any more");
    expect(buttons("no connections, no name")).not.toContain("Get your link");
  });
  test("why nobody new can be connected", () => expect(read("no connections, no service")).toContain("PostLab keeps trying."));
  test("the link can be sent while PostLab sets itself up", () => {
    expect(buttons("setup")).toContain("Copy link");
    expect(buttons("setup")).not.toContain("Connect with a link…");
  });
  test("a new job without connections leads to them", () => {
    expect(buttons("new job, nothing yet")).toContain("Open Connections");
    expect(buttons("new job")).not.toContain("Open Connections");
  });
  test("whose job is on this Mac", () => expect(read("share working")).toContain("Priya"));
});

describe("your other Macs", () => {
  test("a link that works once, then the number to compare", () => {
    expect(read("adding a Mac")).toContain("Open this link on your other Mac within 10 minutes. It works once");
    expect(buttons("adding a Mac")).toContain("Copy link");
    expect(read("a Mac to confirm")).toContain("739 204");
    expect(buttons("a Mac to confirm")).toEqual(expect.arrayContaining(["It's the same", "It's another number"]));
    expect(read("asked the main Mac")).toContain("asks whether the number is the same. This Mac's is: 739 204");
    expect(read("asked the main Mac too late")).toContain("It works once, for 10 minutes.");
  });
  test("a link that adds this Mac says what that means, and wants no name", () => {
    expect(read("Mac link opened")).toContain("Only if you are Srujan.");
    expect(read("Mac link opened")).toContain("What this Mac is connected with by itself ends.");
    expect(buttons("Mac link opened")).toContain("Add this Mac");
    expect(buttons("welcome, by a Mac link")).toContain("Get started");
    expect(read("welcome, by a Mac link")).not.toContain("Your name");
  });
  test("they're removed on the main Mac, and take themselves out elsewhere", () => {
    expect(buttons("several Macs")).toEqual(expect.arrayContaining(["Add another Mac…", "Remove…"]));
    const other = buttons("on another Mac");
    expect(other).toContain("Take this Mac out…");
    for (const only of ["Add another Mac…", "Remove…", "Disconnect…", "Copy link", "Connect with a link…"]) expect(other).not.toContain(only);
    expect(read("on another Mac, nobody yet")).toContain("Connect on your main Mac");
  });
});

describe("which Mac", () => {
  test("any free one, and which that is now", () => expect(read("new job")).toContain("Any free Mac Right now that's Asha's MacBook."));
  test("why a Mac can't take the job", () => {
    expect(read("new job, no host free")).toContain("Studio: can't be reached");
    expect(read("job nobody took")).toContain("Asha's MacBook: busy with a job.");
  });
  test("a pick from Advanced is said in Basic, where Reset undoes it", () => {
    expect(read("new job, picked by hand")).toContain("only on Asha's MacBook");
    expect(buttons("new job, picked by hand")).toContain("Reset");
  });
});

test("the curve says in words what it shows", () => {
  expect(draw(states["job running"])).toMatch(/aria-label="Loss \d\.\d\d at step 1, \d\.\d\d at step 62 of 100"/);
});

test("the numbers beside the curve are round", () => {
  expect(ticks(0, 100, 5)).toEqual([0, 20, 40, 60, 80, 100]);
  expect(ticks(0, 1, 5).filter(Number.isInteger)).toEqual([0, 1]);
  expect(ticks(3, 3, 4)).toEqual([3]);
});

test("times and ids", () => {
  expect([clock(88), clock(3729)]).toEqual(["1:28", "1:02:09"]);
  expect([roughly(54.4), roughly(130), roughly(9000)]).toEqual(["54 s", "2 min", "2.5 h"]);
  expect([shortId("7f3a90b1c2d3c91e"), shortId("s_1")]).toEqual(["7f3a…c91e", "s_1"]);
});
