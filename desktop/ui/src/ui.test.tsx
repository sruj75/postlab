import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, test } from "vitest";
import { App } from "./App";
import type { View } from "./api";
import type { InvitationView, PersonView } from "./core";
import { ticks } from "./Curve";
import { clock, date, left, roughly, shortId, since } from "./format";
import { ModelText } from "./ModelText";
import { EXAMPLES } from "./examples";
import { InviteDialog, Settings } from "./pages/Invite";
import { Leave } from "./pages/Network";
import { LearnedFrom } from "./pages/Written";
import { HTML, learnedFrom, states } from "./states";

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

// Who controls the Mac by voice says what's on the button.
test("a button's own words are the start of its name", () => {
  for (const name of Object.keys(states)) {
    for (const [, attributes, inside] of draw(states[name], true).matchAll(/<button((?:"[^"]*"|[^>"])*)>(.*?)<\/button>/gs)) {
      const label = attributes.match(/ aria-label="([^"]*)"/)?.[1];
      const shown = words(inside).trim().replace(/…$/, "");
      if (label && shown) expect(words(label).slice(0, shown.length), name).toBe(shown);
    }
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
    expect(buttons("job waiting")).toContain("Stop");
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
    expect(buttons("job running")).toContain("Stop");
    expect(buttons("share working")).toContain("Stop job…");
  });
  test("that a host is still held", () => {
    expect(read("job done")).toContain("takes no other job, until you finish");
    expect(read("jobs")).toContain("Its data is still on Asha's MacBook");
    expect(buttons("network")).toContain("Open job");
  });
});

describe("Advanced adds", () => {
  test.each([
    ["job running", "412 tok/s"],
    ["job running", "Checkpoint at step 25"],
    ["job done", "s_1a2b3c"],
    ["start", "New key…"],
    ["network", "endpoint 7f3a…c91e"],
    ["network", "which is slower · 96 ms"],
    ["share working", "s_9f8e7d"],
    ["share on", "Memory for jobs: 75%"],
    ["share on", "home relay"],
  ])("%s: %s", (name, text) => {
    expect(read(name, true)).toContain(text);
    expect(read(name)).not.toContain(text);
  });
});

describe("what can be pressed", () => {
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
  test("the first page asks nothing and says what happens, sharing too", () => {
    expect(buttons("welcome")).toEqual([]);
    expect(read("welcome")).toContain("Welcome to PostLab Train models on your friends' idle Macs.");
    expect(read("welcome")).toContain("People you connect with can use this Mac while it's plugged in");
    expect(read("setup")).toContain("Setting up PostLab");
    expect(read("setup")).not.toContain("Welcome");
    for (const name of ["welcome failed", "setup failed"]) expect(buttons(name)).toEqual(["Retry", "Show full log"]);
  });
});

describe("the start page", () => {
  test("each script is there whole, with how it's started and what its data looks like", () => {
    expect(EXAMPLES[0].code).toContain("def examples(messages)");
    for (const { file, code, start, line } of EXAMPLES) {
      expect(start).toContain(`postlab start ${file} `);
      expect(code).toContain(start);
      for (const key of Object.keys(JSON.parse(line))) expect(code).toContain(`"${key}": "`);
    }
    for (const text of [EXAMPLES[0].code, EXAMPLES[0].start]) expect(read("start")).toContain(text.replace(/\s+/g, " "));
    expect(buttons("start")).toEqual(expect.arrayContaining(EXAMPLES.map((e) => e.title)));
  });
  test("how to install it, and what to say to an agent", () => {
    for (const text of ["postlab-0.6.0-py3-none-any.whl[training]", "postlab skills install", "postlab start my_script.py"]) expect(read("start")).toContain(text);
  });
  test("why scripts can't connect", () => expect(read("start, scripts can't connect")).toContain("Another program uses the address"));
});

test("no outside brands", () => {
  for (const name of Object.keys(states)) for (const advanced of [false, true]) expect(read(name, advanced)).not.toMatch(/tinker|thinking machines|modal|cookbook|spindle/i);
  for (const e of EXAMPLES) expect(JSON.stringify(e)).not.toMatch(/tinker|modal|cookbook|spindle/i);
});

test("the scripts to begin with keep what they trained", () => {
  for (const e of EXAMPLES) expect(e.code).toContain("save_weights_for_sampler");
});

describe("a run's page", () => {
  test("no made-up total, percentage or time left when only the script knows", () => {
    for (const advanced of [false, true]) expect(read("run from code", advanced).replace(/\d+%<\/b>/g, "")).not.toMatch(/Time left|of \d+ Loss|Step 62 of/);
    expect(draw(states["run from code"])).not.toContain("%</span>");
    expect(read("run from code")).toContain("Only your script knows how many are left.");
    expect(read("run that says how many steps")).toContain("Step 62 of 100");
    expect(read("run that says how many steps")).toContain("about 54 s");
  });
  test("held-out loss is a line of its own, in words too", () => {
    expect(read("run from code")).toContain("Held-out examples are never trained on.");
    expect(draw(states["run from code"])).toMatch(/aria-label="Loss \d\.\d\d at step 1, \d\.\d\d at step 62\. Held-out loss 4\.60 at step 0, 1\.39 at step 60"/);
    expect(read("run done")).toContain("Your model is ready: held-out loss 4.60 → 1.39");
  });
  test("what has to stay open", () => {
    expect(read("run from code")).toContain("while PostLab and your script are open");
  });
  test("where it came from", () => {
    expect(read("run from code")).toContain("first run From your code");
  });
  test("where the time went, or that nobody knows", () => {
    expect(read("run from code", true)).toContain("Most of each step is waiting for your script.");
    expect(read("run from code", true)).toContain("Waiting for your script 57%");
    expect(read("run on an older Mac", true)).toContain("too old to say");
    expect(read("job running", true)).not.toContain("Where the time went");
  });
  test("every number it has, the script's own too", () => {
    const text = read("run from code", true);
    for (const name of ["Learning rate", "Tokens per second", "Time per step", "Your script's own reward"]) expect(text).toContain(name);
    expect(read("run that says how many steps", true)).toContain("politeness from your script 0.75");
  });
  test("a run that saved nothing has no model to show", () => {
    expect(read("run done, nothing saved")).toContain("The run is over");
    expect(read("run done, nothing saved")).not.toContain("Your model is ready");
  });
  test("a run without a Mac says what it waits for, and one that moved where", () => {
    expect(read("run waiting for a Mac")).toContain("Studio: on battery. This starts by itself once one is free.");
    expect(read("run waiting for a Mac")).toContain("It takes the first one that's free.");
    expect(buttons("run waiting for a Mac")).toContain("Stop");
    expect(read("run that moved")).toContain("Moved to Apple M1 Pro at step 40, 6 steps done again.");
    expect(draw(states["run that moved"])).toContain(">moved<");
  });
  test("several runs at once, each with its state", () => {
    expect(read("several runs")).toMatch(/lr 1e-4 .*Waiting for a Mac.*lr 3e-4 .*Running Step 31, loss 1\.40/);
    expect(draw(states["several runs"]).match(/disabled=""/g)).toHaveLength(2); // Delete, of the two that go
  });
  test("saved states have a path to copy", () => {
    expect(read("run from code", true)).toContain("On this Mac");
    expect(buttons("run from code", true).filter((b) => b === "Copy path")).toHaveLength(2);
    expect(read("run from code", true)).toContain("to ask, not to train on from");
  });
});

test("the list says how far each run is, and which are from your code", () => {
  expect(read("jobs")).toMatch(/first run From your code · .* Running Step 12, loss 1\.94/);
});

describe("a run that learns from its answers", () => {
  const name = "run that learns from its answers";
  test("the reward is the curve, and higher is better", () => {
    const text = read(name);
    expect(text).toContain("Reward now 0.");
    expect(text).toContain("Higher means better answers, by your own scoring. Held-out questions are never trained on.");
    expect(text).not.toMatch(/loss now|fewer mistakes/i);
    expect(draw(states[name])).toMatch(/aria-label="Reward 0\.\d+ at step \d+, .* Held-out reward 0\.18 at step 0/);
    expect(read(`${name}, done`)).toContain("Your model is ready: held-out reward 0.18 → 0.57");
    expect(read(`${name}, done`)).toContain("it really learned something");
  });
  test("without one it says how to get it, and claims nothing", () => {
    const text = read("run that says no reward");
    expect(text).toContain("the loss doesn't say how good they are. With postlab.log(reward=…)");
    expect(text).not.toContain("Learning well");
  });
  test("who writes the answers, and how many", () => {
    expect(read(name)).toContain("Writing answers for step 63 96 answers so far, about 214 tokens each. 91% ended by themselves");
    expect(read(`${name}, done`)).toContain("The answers of step 62 96 answers, about 214");
    expect(read(name)).toContain("Studio 58");
    expect(read(name)).not.toContain("612");
    expect(read(name, true)).toContain("Studio 58 612 3.2 s Asha's MacBook 26 244 –");
  });
  test("several Macs: who does how much, and what it gains", () => {
    expect(read("run on several Macs")).toContain("3 Macs train it together 2.1× as fast as Asha's MacBook alone, measured over the latest 10 steps. Mac Share of the work Asha's MacBook 34%");
    expect(read("run on several Macs", true)).toContain("Studio 48% 4.3 s 31 MB a second");
    const split = read("run of a model split over several Macs");
    expect(split).toContain("Farid's Air 22% 12 to 20 of 40 about 1.7 GB");
    expect(split).toContain("Your examples are seen by Asha's MacBook and Studio");
    expect(read("run from code")).not.toContain("train it together");
  });
  test("a model that needs your own Mac asks first", () => {
    expect(read("run that needs your Mac too")).toContain("It will be slow to use meanwhile. Use this Mac too");
    expect(read("run waiting for a Mac")).not.toContain("Use this Mac too");
  });
  test("writing has its own part of the time, and only here", () => {
    expect(read(name, true)).toContain("Writing answers 66%");
    expect(read("run from code", true)).not.toContain("Writing answers");
  });
  test("the answers, each with how strongly it was rewarded", () => {
    const html = renderToStaticMarkup(<LearnedFrom job={states[name].job!} learnsWith="PostLab's version of StableReinforce" first={learnedFrom} />);
    const text = words(html);
    expect(text).toContain("Some answers of step 62");
    expect(text).toContain("120 more aren't shown.");
    expect(text).toMatch(/\+0\.38 rewarded .*96.* -0\.63 discouraged .* 0 neither \(nothing\)/);
    expect(text).toContain("It learns with: PostLab's version of StableReinforce. These answers are only on this Mac.");
    expect(html).not.toMatch(/<img|<script/i);
    expect(html).toMatch(/disabled=""[^>]*>Step after/);
  });
});

describe("the network", () => {
  test("no codes, keys or numbers to compare, and it's said who can see what", () => {
    for (const name of Object.keys(states).filter((name) => states[name].app.page === "network" || /^(welcome|share)/.test(name))) {
      if (name === "welcome failed") continue; // "exit code 2"
      expect(read(name)).not.toMatch(/\bpair|\bcode\b|\bkey\b|the number|accept/i);
      expect(draw(states[name])).not.toContain("<input");
    }
    expect(read("start")).toContain("who could read your examples");
    expect(read("network")).toContain("The owner of a Mac that works on your run could read your examples.");
    expect(read("share on")).toContain("Your 2 connections can use this Mac, one run at a time, while it's plugged in. They can't run programs or see your files.");
  });
  test("before anybody is there it's the link itself, and under which name", () => {
    const page = read("nobody yet");
    expect(page).toContain("Train on your friends' Macs Send this link to people you know.");
    expect(page).toContain("example.test/connect/#1.");
    expect(page).toContain("Ends in 7 days, for any number of people");
    expect(page).toContain("They see you as Srujan · Change name");
    expect(buttons("nobody yet")).toEqual(expect.arrayContaining(["Copy", "Change", "Change name", "All links (1)"]));
    expect(buttons("nobody yet")).not.toContain("Invite people");
    expect(read("nobody yet, no link")).toContain("Making your link…");
    expect(buttons("nobody yet, no link")).not.toContain("Copy");
  });
  test("with people it's about them, and inviting is one button", () => {
    expect(buttons("network").filter((b) => /link|Copy|Cancel/.test(b))).toEqual([]);
    expect(buttons("network")).toContain("Invite people");
    expect(read("network")).not.toMatch(/Ends in|example\.test/);
  });
  const invite = (first: "link" | "settings" | "all", network = states.network.network) => renderToStaticMarkup(<InviteDialog network={network} first={first} close={() => {}} />);
  test("the invite window: the newest link, how long it works and for how many", () => {
    const { invitations } = states.network.network;
    expect(words(invite("link"))).toContain("Whoever presses this link is connected with you.");
    expect(words(invite("link"))).toContain("Ends in 7 days, for any number of people Change");
    const terms = (n: number) => words(invite("link", { ...states.network.network, invitations: [invitations[n]] }));
    expect(terms(1)).toContain("Ends in 12 hours, for 10 people, 4 joined");
    expect(terms(2)).toContain("Never ends, for any number of people");
  });
  test("every link says who joined by it, and can be cancelled", () => {
    const all = words(invite("all"));
    expect(all).toMatch(/Nobody joined yet Made \d+:\d+.*? · ends in 7 days Cancel link/);
    expect(all).toMatch(/Asha, Ben and 2 more joined Made .*? · ends in 12 hours · for 10 people Cancel link/);
    expect(all).toContain("Cancelling a link disconnects nobody.");
  });
  test("a changed link starts as it is, and one for everybody for ever says what that means", () => {
    const { invitations } = states.network.network;
    const settings = (now?: InvitationView) => renderToStaticMarkup(<Settings now={now} done={() => {}} />);
    const chosen = (html: string) => [...html.matchAll(/<input[^>]* checked=""[^>]*\/><span>(.*?)<\/span>/g)].map(([, words]) => words);
    expect(chosen(settings())).toEqual(["7 days", "No limit"]);
    expect(chosen(settings(invitations[1]))).toEqual(["7 days", "10"]);
    expect(chosen(settings(invitations[2]))).toEqual(["Never", "No limit"]);
    const warns = "Anyone who ever gets this link can connect with you, until you cancel it.";
    expect(words(settings(invitations[2]))).toContain(warns);
    expect(words(settings(invitations[0]))).toContain("The one you sent before keeps working.");
  });
  test("disconnecting says that the links stop working for them, and what ends", () => {
    const [asha, ben] = states.network.network.people;
    const dialog = (person: PersonView) => words(renderToStaticMarkup(<Leave person={person} attempt={() => {}} close={() => {}} />));
    expect(dialog(ben)).toContain("the links you've sent stop working for Ben");
    expect(dialog(ben)).not.toContain("and ends");
    expect(dialog(asha)).toContain("Your run “Qwen 2.5 · 0.5B” is on Asha's Mac and ends.");
  });
  test("everybody's Macs, and only in Advanced how they're reached", () => {
    const page = read("network");
    expect(page).toContain("1 Mac idle for your runs right now");
    expect(page).toContain("Asha Apple M1 Pro, 16 GB Waiting for you to finish Open job");
    expect(page).toMatch(/Apple M2 Max, 64 GB Offline · last seen/);
    expect(page).not.toMatch(/18 ms|relay/);
    expect(read("network", true)).toContain("Direct · 18 ms · models up to 12 GB");
    expect(read("network", true)).toContain("Through a relay, which is slower · 96 ms");
    expect(read("network, all busy")).toContain("No Mac is idle right now");
  });
  test("whose link I pressed is there at once: offline, or why it came to nothing", () => {
    expect(read("network")).toContain("Dina You're connected as soon as both your Macs are on.");
    expect(read("network")).toContain("for a new one. Remove");
    expect(read("only waiting")).toContain("No Mac is idle right now");
  });
  test("a link opened anywhere asks once, with one button", () => {
    expect(read("link opened")).toContain("Connect with Farid? You can then use each other's Macs while they're idle. You can disconnect at any time.");
    expect(buttons("link opened")).toContain("Connect");
    expect(read("link opened, no good")).toContain("This link isn't complete.");
    expect(buttons("link opened, no good")).not.toContain("Connect");
    expect(buttons("welcome, by a link")).toEqual(["Cancel", "Connect"]); // while it installs itself
    expect(read("welcome, connecting")).toContain("You're connected with Farid once this is done and both your Macs are on.");
  });
  test("why nobody can be reached, if it's this Mac", () => expect(read("nobody yet, no internet")).toContain("This Mac isn't connected to the internet."));
  test("whose job is on this Mac", () => expect(read("share working")).toContain("Priya"));
});

describe("your other Macs", () => {
  test("a link that works once, and that whoever opens it is in", () => {
    expect(read("adding a Mac")).toContain("Open this link on your other Mac within 10 minutes. It works once");
    expect(read("adding a Mac")).toContain("send it only to yourself");
    expect(buttons("adding a Mac")).toContain("Copy link");
    expect(read("becoming one of my Macs")).toContain("This Mac is added once your main Mac is on too.");
    expect(read("becoming one of my Macs, too late")).toContain("It works once, for 10 minutes.");
  });
  test("a link that adds this Mac says what that means", () => {
    expect(read("Mac link opened")).toContain("Only if you made this link yourself, on your main Mac, in the last 10 minutes.");
    expect(read("Mac link opened")).toContain("What this Mac is connected with by itself ends.");
    expect(buttons("Mac link opened")).toContain("Add this Mac");
  });
  test("they're removed on the main Mac, and take themselves out elsewhere", () => {
    expect(buttons("several Macs")).toContain("Add another Mac…");
    expect(draw(states["several Macs"])).toContain('aria-label="More for Apple M4, 24 GB"');
    const other = buttons("on another Mac");
    expect(draw(states["on another Mac"])).toContain('aria-label="More for This Mac"');
    expect(draw(states["on another Mac"])).not.toContain("More for Asha");
    for (const only of ["Add another Mac…", "Invite people", "Copy", "Change"]) expect(other).not.toContain(only);
    expect(read("on another Mac, nobody yet")).toContain("Invite people on your main Mac");
  });
});

describe("which Mac", () => {
  test("why a Mac can't take the job", () => {
    expect(read("job nobody took")).toContain("Asha's MacBook: busy with a job.");
  });
  test("a run that has no Mac yet, or never got one, isn't somebody's", () => {
    expect(read("run getting ready")).toContain("No Mac yet");
    expect(read("job nobody took")).toContain("This run ended before a Mac took it.");
    for (const name of ["run getting ready", "job nobody took"]) expect(read(name)).not.toMatch(/its owner|Does the work/);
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

test("until when a link works", () => {
  const now = new Date(2026, 11, 22, 14, 40).getTime();
  expect([left(now + 7 * 864e5, now), left(now + 864e5 + 1, now), left(now + 864e5, now), left(now + 1, now)]).toEqual(["7 days", "2 days", "24 hours", "1 hour"]);
  expect(since(now, now + 864e5)).toBe(date(now));
  expect(since(now, now)).toMatch(/40/);
});

test("times and ids", () => {
  expect([clock(88), clock(3729)]).toEqual(["1:28", "1:02:09"]);
  expect([roughly(54.4), roughly(130), roughly(9000)]).toEqual(["54 s", "2 min", "2.5 h"]);
  expect([shortId("7f3a90b1c2d3c91e"), shortId("s_1")]).toEqual(["7f3a…c91e", "s_1"]);
});
