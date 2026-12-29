// Made-up states of every page, for the tests and for looking at them without the app.
import type { View } from "./api";
import type { ConnectionsView, DraftView, HostView, JobView, NumberView, PersonView, ShareView } from "./core";

export const HTML = '<img src=x onerror="alert(1)"><script>alert(2)</script>';
const NOW = Date.UTC(2026, 11, 22, 12);

const curve = (steps: number, total = 100): [number, number][] =>
  Array.from({ length: steps }, (_, i) => {
    const step = i + 1;
    return [step, 0.92 + 3.7 * Math.exp(-step / (total * 0.24)) + 0.12 * Math.sin(step * 2.1) * Math.exp(-step / 90) + 0.06 * Math.sin(step * 5.3)];
  });

const numbers = (steps: number): NumberView[] => [
  { name: "loss", points: curve(steps) },
  { name: "lr", points: curve(steps).map(([step]) => [step, 1e-4]) },
  { name: "tokens", points: curve(steps).map(([step]) => [step, 150 + ((step * 37) % 60)]) },
  { name: "secondsPerStep", points: curve(steps).map(([step]) => [step, 1.4 + ((step * 7) % 10) / 20]) },
  { name: "tokensPerSecond", points: curve(steps).map(([step]) => [step, 120 + ((step * 13) % 40)]) },
];

const asha: HostView = {
  id: "h1",
  name: "Asha's MacBook",
  mac: "Apple M1 Pro, 16 GB",
  status: "Available",
  tone: "good",
  advice: null,
  canTakeJobs: true,
  yours: false,
  seen: null,
  specs: { chip: "Apple M1 Pro", memoryGb: 16, maxModelGb: 12, macos: "26.5", engine: "PostLab 0.6.0", onBattery: false },
  path: { relay: false, rttMs: 18.4 },
  endpointId: "7f3a90b1c2d3e4f5a6b7c8d9e0f1a2b3c4d5e6f7a8b9c0d1e2f3a4b5c6d7c91e",
  heldBy: null,
};
const busy: HostView = { ...asha, id: "h2", name: "Ben's Mac mini", mac: "Apple M4, 24 GB", status: "Busy", tone: "warn", advice: "It's working on another job.", canTakeJobs: false, path: { relay: true, rttMs: 96 } };
const offline: HostView = { ...asha, id: "h3", name: "Studio", mac: "Apple M2 Max, 64 GB", seen: NOW, status: "Offline", tone: "plain", advice: "Check that it's awake, online and sharing.", canTakeJobs: false, specs: null, path: null };
const holding: HostView = { ...asha, status: "Waiting for you to finish", tone: "warn", canTakeJobs: false, yours: true, heldBy: "j1" };

const ben: PersonView = { person: "p2", name: "Ben", macs: ["h2", "h3"], yourRun: null };
const connections: ConnectionsView = {
  name: "Srujan",
  link: "https://connect.example/connect#1.3qv0b0hT1m0c5dYkQpXw7uJ2sKfL8nRz4aEoVtGiBxM.Zp9s2LkQe7YvUa1WcXr5TnB8mJd3HgFoKiEw6RtSyDq.U3J1amFu",
  problem: null,
  requests: [{ person: "p3", name: "Chen", number: "482 913" }],
  people: [{ person: "p1", name: "Asha", macs: ["h1"], yourRun: "Qwen 2.5 · 0.5B" }, ben],
  waiting: [
    { person: "p4", name: "Dina", number: "071 204", ended: false },
    { person: "p5", name: HTML, number: "555 001", ended: true },
  ],
  asking: null,
  idle: 1,
  isMain: true,
  myMacs: [],
  adding: null,
  newMac: null,
  joining: null,
};
const mini: HostView = { ...asha, id: "h5", name: "Srujan's Apple M4, 24 GB", mac: "Apple M4, 24 GB" };
const alone: ConnectionsView = { ...connections, requests: [], people: [], waiting: [], idle: 0 };

const draft: DraftView = {
  hostId: "h1",
  any: true,
  whyNot: ["Ben's Mac mini: busy with a job"],
  baseModel: "unsloth/Qwen2.5-0.5B-Instruct-bnb-4bit",
  models: [
    { id: "unsloth/Qwen2.5-0.5B-Instruct-bnb-4bit", name: "Qwen 2.5 · 0.5B", aboutGb: 1, fits: true, tested: true, licence: "Apache 2.0" },
    { id: "unsloth/Qwen2.5-1.5B-Instruct-bnb-4bit", name: "Qwen 2.5 · 1.5B", aboutGb: 2, fits: true, tested: false, licence: "Apache 2.0" },
    { id: "unsloth/Qwen2.5-7B-Instruct-bnb-4bit", name: "Qwen 2.5 · 7B", aboutGb: 8, fits: false, tested: false, licence: "Apache 2.0" },
  ],
  dataset: { name: "Pirate sample", checking: false, ok: true, result: "118 examples, all usable" },
  settings: { steps: 100, batchSize: 4, learningRate: 1e-4, rank: 32 },
  custom: false,
  missing: null,
  problem: null,
};

const running: JobView = {
  id: "j1",
  model: "Qwen 2.5 · 0.5B",
  dataset: "Pirate sample",
  hostName: "Asha's MacBook",
  hostId: "h1",
  createdAt: NOW,
  running: true,
  cancelling: false,
  done: false,
  status: "Training",
  tone: "good",
  progress: "Step 62 of 100",
  step: 62,
  totalSteps: 100,
  examples: 118,
  points: curve(62),
  heldOut: [],
  checkpoints: [25, 50],
  resumedFrom: null,
  cutAt: null,
  numbers: numbers(62),
  time: null,
  saved: [],
  firstLoss: 4.52,
  loss: 1.27,
  trend: "Learning well",
  trendTone: "good",
  tokensPerSecond: 412.4,
  secondsLeft: 54,
  seconds: 88,
  downloaded: null,
  notes: [],
  failure: null,
  answers: [],
  settings: { steps: 100, batchSize: 4, learningRate: 1e-4, rank: 32 },
  sessionId: null,
  hasAdapter: false,
  isCode: false,
  name: null,
  recipeRun: null,
  carryOn: null,
  seed: null,
  download: null,
  result: null,
};
const done: JobView = {
  ...running,
  running: false,
  done: true,
  status: "Done",
  progress: "Step 100 of 100",
  step: 100,
  points: curve(100),
  checkpoints: [25, 50, 75, 100],
  loss: 0.98,
  seconds: 142,
  secondsLeft: null,
  answers: [{ prompt: "Where is the treasure?", base: "I don't have information about a specific treasure.", finetuned: "Arrr, matey! It be buried **beneath the old palm**!" }],
  sessionId: "s_1a2b3c",
  hasAdapter: true,
  download: "65 MB in 15 s",
  result: {
    text: "Asha's MacBook keeps this job's data, and takes no other job, until you finish. By itself it's free after 30 idle minutes, and the data is deleted after 24 hours.",
    reachable: true,
    canTry: true,
    finished: false,
    finishing: false,
    problem: null,
  },
};

const code: JobView = {
  ...running,
  dataset: "",
  name: "first run",
  isCode: true,
  totalSteps: null,
  examples: null,
  secondsLeft: null,
  progress: "Step 62",
  heldOut: [0, 20, 40, 60].map((step) => [step, 1.1 + 3.5 * Math.exp(-step / 24)]),
  settings: { steps: null, batchSize: null, learningRate: null, rank: 32 },
  seed: 7281,
  numbers: [...numbers(62), { name: "examples", points: curve(62).map(([step]) => [step, 4]) }, { name: `reward ${HTML}`, points: curve(62) }],
  time: { text: "Most of each step is waiting for your script. What it does between the calls is what slows this run down.", mac: 31, sending: 12, script: 57, steps: curve(60).map(([step]) => ({ step: step + 2, mac: 0.7 + (step % 5) / 10, sending: 0.2 + (step % 3) / 20, script: step % 10 ? 1.2 : 3.4 })) },
  saved: [
    { name: "step-50", path: "postlab://run:train:0/weights/step-50", step: 50, toAsk: false, keptUntil: NOW + 864e5 },
    { name: "final", path: "postlab://run:train:0/sampler_weights/final", step: 25, toAsk: true, keptUntil: null },
  ],
};
const recipe: JobView = {
  ...code,
  name: "Chat",
  recipeRun: "calm-lark-103a6e767016",
  totalSteps: 100,
  examples: 400,
  secondsLeft: 54,
  progress: "Step 62 of 100",
  numbers: [...numbers(62), { name: "eval/better", points: [[0, 0.4], [60, 0.75]] }],
};
const cutOff: JobView = { ...recipe, running: false, status: "Cut off", tone: "warn", secondsLeft: null, cutAt: 62, failure: { code: "on_battery", text: "The host Mac was unplugged." }, carryOn: { text: "It can carry on from step 50, with everything it had learned until then.", can: true } };

const share: ShareView = {
  title: "Ready for a job",
  detail: "Your connections can start a job here at any time.",
  tone: "good",
  on: true,
  job: null,
  reach: { text: "Reachable from anywhere", tone: "good" },
  endpointId: "91bd90b1c2d3e4f5a6b7c8d9e0f1a2b3c4d5e6f7a8b9c0d1e2f3a4b5c6d707fa",
  relay: "euc1-1.relay.n0.iroh.link",
  lidNotice: false,
  notice: null,
  settingsPending: false,
  memoryCapPercent: 75,
  memoryCapGb: 6,
  onlyOnPower: true,
  chip: "Apple M2",
  memoryGb: 8,
  onBattery: false,
  batteryPercent: 82,
  openAtLogin: true,
};

export const home: View = {
  app: { screen: "home", page: "start", advanced: false, version: "0.4.0", jobRunning: false, shareBadge: null, selfTestRunning: false, setup: null, broken: null, ask: null, requests: 0, scripts: { url: "http://127.0.0.1:8791", ready: true, problem: null, install: "pip install '/Applications/PostLab.app/Contents/Resources/python/postlab-0.6.0-py3-none-any.whl[training]'" }, updating: false, update: null },
  connections,
  hosts: [asha, busy],
  draft,
  jobs: [],
  job: null,
  chat: null,
  share,
  selfTest: { running: false, status: "Ready", tone: "plain", steps: 50, points: [], passed: null, checks: [], answers: [], report: null, last: null },
};

const on = (page: View["app"]["page"], change: Partial<View>, app: Partial<View["app"]> = {}): View => ({ ...home, ...change, app: { ...home.app, page, ...app } });
const setup = { titles: ["Python", "PyTorch and PostLab", "Check"], step: 1, problem: null, lines: ["Downloading torch (84.0MiB)"], log: "setup.log" };
const row = { id: "j1", model: done.model, dataset: done.dataset, host: done.hostName, createdAt: NOW, status: "Done", tone: "good", step: 100, loss: 0.98, curve: curve(100).filter(([step]) => step % 4 === 0).map(([, value]) => value), unfinished: true, isCode: false, isRecipe: false, name: null } as const;
const friendsJob = { owner: "Priya", model: "Qwen 2.5 · 0.5B", sessionId: "s_9f8e7d", startedAt: NOW, lastActivity: NOW, step: 31, loss: 1.8, memoryGb: 2.1, trained: false };

export const states: Record<string, View> = {
  welcome: on("start", { hosts: [], connections: { ...alone, name: null, link: null } }, { screen: "welcome" }),
  "welcome, by a link": on("start", { hosts: [], connections: { ...alone, name: null, link: null, asking: { name: "Farid", addsMac: false, problem: null } } }, { screen: "welcome" }),
  setup: on("newJob", { hosts: [], connections: alone }, { screen: "setup", setup }),
  "setup failed": on("newJob", {}, { screen: "setup", setup: { ...setup, problem: "exit code 2", lines: ["error: network unreachable"] } }),
  updating: on("newJob", {}, { updating: true }),
  "update ready": on("newJob", {}, { update: { version: "0.5.1", text: "It installs by itself once you close this window.", can: true } }),
  "update waiting": on("share", { share: { ...share, job: friendsJob } }, { update: { version: "0.5.1", text: "It installs when your friend's job on this Mac is over.", can: false } }),
  broken: on("newJob", {}, { broken: "it's missing its Python files" }),

  start: home,
  "start, scripts can't connect": on("start", {}, { scripts: { ...home.app.scripts, ready: false, problem: "Another program uses the address PostLab needs for scripts." } }),

  "new job": on("newJob", {}),
  "new job, nothing yet": on("newJob", { hosts: [], draft: { ...draft, hostId: null, whyNot: [], dataset: null, missing: "You're not connected with anyone yet." } }),
  "new job, picked by hand": on("newJob", { draft: { ...draft, any: false, custom: true } }),
  "new job, no host free": on("newJob", { hosts: [busy, offline], draft: { ...draft, hostId: null, whyNot: ["Ben's Mac mini: busy with a job", "Studio: can't be reached"], missing: "No Mac can take this job right now." } }),
  "new job, bad dataset": on("newJob", { draft: { ...draft, dataset: { name: `${HTML}.jsonl`, checking: false, ok: false, result: `Line 3: ${HTML}` }, missing: "The dataset has a problem.", problem: "No Mac can take this job right now. See Connections for why." } }),
  "new job, custom": on("newJob", { draft: { ...draft, baseModel: "unsloth/Other-bnb-4bit", settings: { steps: 120, batchSize: 2, learningRate: 5e-5, rank: 16 }, custom: true } }),

  "no jobs": on("jobs", {}),
  jobs: on("jobs", { jobs: [{ ...row, id: "j3", dataset: "from a script", name: "first run", isCode: true, status: "Running", tone: "plain", step: 12, loss: 1.94, curve: curve(12).map(([, value]) => value), unfinished: false }, row, { ...row, id: "j2", dataset: `${HTML}`, status: "Failed", tone: "bad", step: 0, loss: null, curve: [], unfinished: false }] }),
  "job starting": on("jobs", { job: { ...running, status: "Starting…", tone: "plain", progress: "Starting…", step: 0, totalSteps: null, examples: null, points: [], checkpoints: [], firstLoss: null, loss: null, trend: "Too early to tell", trendTone: "plain", tokensPerSecond: null, secondsLeft: null, seconds: null } }, { jobRunning: true }),
  "job running": on("jobs", { job: running }, { jobRunning: true, shareBadge: "On" }),
  "job cancelling": on("jobs", { job: { ...running, cancelling: true, status: "Cancelling…", secondsLeft: null } }, { jobRunning: true }),
  "job downloading": on("jobs", { hosts: [{ ...asha, path: { relay: true, rttMs: 96 } }], job: { ...running, status: "Downloading", progress: "Downloading the adapter: 40%", downloaded: 0.4, notes: ["This goes through a relay, because the two Macs couldn't connect directly. It can take 20 minutes or more.", "The host restarted; resumed from step 25."] } }, { jobRunning: true }),
  "job waiting": on("jobs", { hosts: [{ ...asha, status: "On battery: not taking jobs", tone: "warn", canTakeJobs: false, specs: { ...asha.specs!, onBattery: true } }], job: { ...running, status: "Waiting", tone: "warn", progress: "Waiting at step 62 of 100", tokensPerSecond: null, secondsLeft: null, notes: ["The host Mac was unplugged. Once it's plugged in again, this carries on from step 50 by itself. Keep PostLab open."] } }, { jobRunning: true }),
  "job cut off": on("jobs", { hosts: [{ ...asha, status: "Offline", tone: "bad", advice: "Can't reach it. Is that Mac awake and online, with Share this Mac on?", canTakeJobs: false, specs: null, path: null }], job: { ...running, status: "Waiting", tone: "warn", progress: "Waiting at step 62 of 100", tokensPerSecond: null, secondsLeft: null, notes: ["Can't reach Asha's MacBook right now. This carries on by itself once the connection is back. If that takes more than a minute, the job stops."] } }, { jobRunning: true }),
  "job failed": on("jobs", { hosts: [], job: { ...running, hostId: null, running: false, status: "Failed", tone: "bad", trend: "Going up", trendTone: "warn", failure: { code: "on_battery", text: "The host Mac was unplugged." } } }),
  "job nobody took": on("jobs", { job: { ...running, hostId: null, running: false, status: "Failed", tone: "bad", points: [], failure: { code: "no_mac", text: "No Mac could take this job. Asha's MacBook: busy with a job. Studio: can't be reached." } } }),
  "run waiting for its first step": on("jobs", { job: { ...code, status: "Waiting for its first step", tone: "plain", progress: "Step 0", step: 0, points: [], heldOut: [], checkpoints: [], numbers: [], time: null, saved: [], firstLoss: null, loss: null, tokensPerSecond: null, trend: "Too early to tell", trendTone: "plain" } }, { jobRunning: true }),
  "run from code": on("jobs", { job: code }, { jobRunning: true }),
  "run on an older Mac": on("jobs", { job: { ...code, time: null } }, { jobRunning: true }),
  "run from a recipe": on("jobs", { job: { ...recipe, resumedFrom: 25 } }, { jobRunning: true }),
  "run cut off": on("jobs", { job: cutOff }),
  "run that can't carry on": on("jobs", { job: { ...cutOff, carryOn: { text: "It can't carry on: its saved state is gone. The Mac deletes it after 24 hours.", can: false } } }),
  "run stopped": on("jobs", { job: { ...cutOff, status: "Stopped by you", tone: "plain", failure: null } }),
  "run done": on("jobs", { hosts: [asha], job: { ...code, running: false, done: true, status: "Done", hasAdapter: true, result: { ...done.result!, text: "Asha's MacBook is free again. It keeps what this run saved for 24 hours, or until you finish." } } }),
  "run done, nothing saved": on("jobs", { hosts: [asha], job: { ...code, running: false, done: true, status: "Done", heldOut: [], saved: [], result: { ...done.result!, canTry: false } } }),
  "job done": on("jobs", { hosts: [holding], job: done }),
  "job finished": on("jobs", { job: { ...done, result: { ...done.result!, text: "Asha's MacBook is free, and this job's data on it is deleted. The adapter on this Mac stays.", reachable: false, canTry: false, finished: true } } }),
  "job can't finish": on("jobs", { hosts: [{ ...holding, status: "Offline" }], job: { ...done, result: { ...done.result!, reachable: false, canTry: false, problem: "Couldn't finish: Asha's MacBook can't be reached right now. See Connections for why." } } }),
  chat: on("jobs", {
    hosts: [holding],
    job: done,
    chat: {
      jobId: "j1",
      running: true,
      problem: null,
      exchanges: [
        { id: 1, prompt: "How do I make tea?", base: `1. **Boil water**\n2. Add \`tea\`\n${HTML}`, finetuned: "Arrr! See [the map](https://example.com).", problem: null },
        { id: 2, prompt: HTML, base: "Hello!", finetuned: null, problem: null },
      ],
    },
  }),
  "chat ended": on("jobs", { hosts: [holding], job: done, chat: { jobId: "j1", running: false, problem: "The chat ended: the host can't be reached.", exchanges: [{ id: 1, prompt: "Hi", base: null, finetuned: null, problem: "No answer." }] } }),

  "no connections": on("connections", { hosts: [], connections: alone }),
  "no connections, no service": on("connections", { hosts: [], connections: { ...alone, problem: "Can't connect with anybody new right now. PostLab keeps trying." } }),
  "no connections, no name": on("connections", { hosts: [], connections: { ...alone, name: null, link: null } }),
  connections: on("connections", { hosts: [holding, busy, offline] }, { requests: 1 }),
  "connections, all busy": on("connections", { hosts: [busy], connections: { ...connections, requests: [], waiting: [], people: [ben], idle: 0 } }),
  "link opened": on("start", { connections: { ...connections, asking: { name: "Farid", addsMac: false, problem: null } } }),
  "link opened, no name": on("connections", { hosts: [], connections: { ...alone, name: null, link: null, asking: { name: "Farid", addsMac: false, problem: null } } }),
  "link opened, no good": on("connections", { connections: { ...connections, asking: { name: "", addsMac: false, problem: "This isn't a whole PostLab link. Ask for it again." } } }),

  "adding a Mac": on("connections", { connections: { ...connections, adding: { link: "https://connect.example/connect#mac1.3qv0b0hT1m0c5dYkQpXw7uJ2sKfL8nRz4aEoVtGiBxM.T7xb2LkQe7YvUa1WcXr5TnB8mJd3HgFoKiEw6RtSyDq.U3J1amFu", until: NOW + 6e5 } } }),
  "a Mac to confirm": on("connections", { connections: { ...connections, newMac: { person: "p9", number: "739 204" } } }, { requests: 2 }),
  "several Macs": on("connections", { hosts: [holding, busy, offline, mini], connections: { ...connections, myMacs: [{ host: "h5", person: "p9" }] } }),
  "on another Mac": on("connections", { hosts: [asha, busy, offline, mini], connections: { ...connections, link: null, requests: [], waiting: [], isMain: false, myMacs: [{ host: "h5", person: null }] } }),
  "on another Mac, nobody yet": on("connections", { hosts: [mini], connections: { ...alone, link: null, isMain: false, myMacs: [{ host: "h5", person: null }] } }),
  "asked the main Mac": on("connections", { hosts: [], connections: { ...alone, name: null, link: null, joining: { person: "p1", name: "Srujan", number: "739 204", ended: false } } }),
  "asked the main Mac too late": on("connections", { hosts: [], connections: { ...alone, name: null, link: null, joining: { person: "p1", name: "Srujan", number: "739 204", ended: true } } }),
  "Mac link opened": on("connections", { connections: { ...connections, asking: { name: "Srujan", addsMac: true, problem: null } } }),
  "welcome, by a Mac link": on("start", { hosts: [], connections: { ...alone, name: null, link: null, asking: { name: "Srujan", addsMac: true, problem: null } } }, { screen: "welcome" }),

  "share off": on("share", { share: { ...share, title: "Not sharing", detail: "Turn this on to let your connections use this Mac.", tone: "plain", on: false, reach: null, endpointId: null, relay: null } }),
  "share on": on("share", { share: { ...share, lidNotice: true } }, { shareBadge: "On" }),
  "share working": on("share", { share: { ...share, title: "Working on a friend's job", detail: "This Mac stays awake until the job ends.", job: friendsJob, settingsPending: true } }, { shareBadge: "Training" }),
  "share paused": on("share", { share: { ...share, title: "Paused: battery low", detail: "Plug in to take jobs.", tone: "warn", onlyOnPower: false, onBattery: true, batteryPercent: 28, notice: "The job stopped because the battery got low." } }, { shareBadge: "Paused" }),
  "share failed": on("share", { share: { ...share, title: "Sharing stopped", detail: "The engine stopped: out of disk space.", tone: "bad", reach: null } }, { shareBadge: "Error" }),
  "share trained": on("share", { share: { ...share, title: "Done: waiting for your friend to finish", detail: "The training is over. This Mac is free once your friend presses Finish, or after 30 minutes without use.", job: { ...friendsJob, step: 50, trained: true } } }, { shareBadge: "Done" }),
  "share asked to stop": on("share", { share: { ...share, job: friendsJob } }, { ask: "stopSharing" }),
  "job asked to stop": on("share", { share: { ...share, job: friendsJob } }, { ask: "stopJob" }),

  "self-test": on("selfTest", {}),
  "self-test running": on("selfTest", { selfTest: { ...home.selfTest, running: true, status: "Training: step 20 of 50", points: curve(20, 50) } }, { selfTestRunning: true }),
  "self-test passed": on("selfTest", {
    selfTest: {
      ...home.selfTest,
      status: "Self-test passed",
      tone: "good",
      points: curve(50, 50),
      passed: true,
      checks: [
        { title: "Loss went down", passed: true, detail: "4.52 → 0.98" },
        { title: "It talks like a pirate", passed: true, detail: "3 of 3 answers" },
      ],
      answers: [{ prompt: "Where is the treasure?", base: "I don't know.", finetuned: `Arrr! ${HTML}`, basePirate: false, finetunedPirate: true }],
      report: "/Users/me/Library/Application Support/PostLab/selftest/report.json",
      last: { at: NOW, passed: true },
    },
  }),
  "self-test failed": on("selfTest", { selfTest: { ...home.selfTest, status: "It didn't finish: the engine stopped", tone: "bad", last: { at: NOW, passed: false } } }),
};
