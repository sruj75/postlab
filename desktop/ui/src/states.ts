// Made-up states of every page, for the tests and for looking at them without the app.
import type { View } from "./api";
import type { AnswersView, DraftView, HostView, JobView, NetworkView, NumberView, PersonView, ShareView, TeamMacView } from "./core";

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
const network: NetworkView = {
  name: "Srujan",
  problem: null,
  invitations: [
    { id: "i2", link: "https://example.test/connect/#1.3qv0b0hT1m0c5dYkQpXw7uJ2sKfL8nRz4aEoVtGiBxM.Zp9s2LkQe7YvUa1WcXr5TnB8mJd3HgFoKiEw6RtSyDq.k9.U3J1amFu", made: Date.now(), until: Date.now() + 7 * 864e5 },
    { id: "i1", link: "https://example.test/connect/#1.3qv0b0hT1m0c5dYkQpXw7uJ2sKfL8nRz4aEoVtGiBxM.Zp9s2LkQe7YvUa1WcXr5TnB8mJd3HgFoKiEw6RtSyDq.h2.U3J1amFu", made: Date.now() - 6.5 * 864e5, until: Date.now() + 0.5 * 864e5 },
  ],
  people: [{ person: "p1", name: "Asha", macs: ["h1"], yourRun: "Qwen 2.5 · 0.5B" }, ben],
  waiting: [
    { person: "p4", name: "Dina", problem: null },
    { person: "p5", name: HTML, problem: `This invitation was already used. Ask ${HTML} for a new one.` },
  ],
  asking: null,
  idle: 1,
  isMain: true,
  myMacs: [],
  adding: null,
  joining: null,
};
const mini: HostView = { ...asha, id: "h5", name: "Srujan's Apple M4, 24 GB", mac: "Apple M4, 24 GB" };
const alone: NetworkView = { ...network, invitations: [], people: [], waiting: [], idle: 0 };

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
  moves: [],
  cutAt: null,
  numbers: numbers(62),
  time: null,
  writing: null,
  team: null,
  asksForThisMac: false,
  rewards: null,
  learnsWith: null,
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
  time: { text: "Most of each step is waiting for your script. What it does between the calls is what slows this run down.", writing: 0, mac: 31, sending: 12, script: 57, steps: curve(60).map(([step]) => ({ step: step + 2, writing: 0, mac: 0.7 + (step % 5) / 10, sending: 0.2 + (step % 3) / 20, script: step % 10 ? 1.2 : 3.4 })) },
  saved: [
    { name: "step-50", path: "postlab://run:train:0/weights/step-50", step: 50, toAsk: false, keptUntil: NOW + 864e5, here: true },
    { name: "final", path: "postlab://run:train:0/sampler_weights/final", step: 25, toAsk: true, keptUntil: NOW + 864e5, here: false },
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
const teamMac = (name: string, share: number, seconds: number): TeamMacView => ({ name, share, seconds, layers: null, memoryGb: null, bytesPerSecond: 31_400_000 });
const grows = (steps: number): [number, number][] => curve(steps).map(([step]) => [step, 0.62 - 0.5 * Math.exp(-step / 30) + (step % 7) / 90]);
const rewards: JobView = {
  ...recipe,
  name: "RightAnswers",
  heldOut: [],
  writing: {
    step: 63,
    answers: 96,
    length: 214.4,
    ended: 91,
    macs: [
      { name: "Studio", answers: 58, tokensPerSecond: 612.4, weightsSeconds: 3.2 },
      { name: "Asha's MacBook", answers: 26, tokensPerSecond: 244.1, weightsSeconds: null },
      { name: "Farid's Air", answers: 12, tokensPerSecond: 121.7, weightsSeconds: 4.25 },
    ],
  },
  rewards: { points: grows(62), heldOut: [[0, 0.18], [30, 0.41], [60, 0.57]] },
  learnsWith: "PostLab's version of StableReinforce",
  numbers: [...numbers(62), { name: "reward", points: grows(62) }, { name: "eval/reward", points: [[0, 0.18], [60, 0.57]] }, { name: "endedThemselves", points: grows(62) }, { name: "answers", points: curve(62).map(([step]) => [step, 128]) }],
  time: { text: "Most of each step is writing answers. Every other Mac that's idle and has the memory helps with that.", writing: 66, mac: 25, sending: 5, script: 4, steps: curve(60).map(([step]) => ({ step: step + 2, writing: 20 + (step % 5), mac: 8, sending: 1.5, script: 1 })) },
};
export const learnedFrom: AnswersView = {
  steps: [60, 61, 62],
  step: 62,
  leftOut: 120,
  questions: [
    { question: `A baker has 12 trays with 8 rolls each. How many rolls? ${HTML}`, answers: [{ text: "12 × 8 = 96, so **96**.", strength: 0.375 }, { text: `${HTML} 20`, strength: -0.625 }, { text: "", strength: 0 }] },
    { question: "What is half of 90?", answers: [{ text: "45", strength: 0.25 }] },
  ],
};
const cutOff: JobView = { ...recipe, running: false, status: "Cut off", tone: "warn", secondsLeft: null, cutAt: 62, failure: { code: "on_battery", text: "The host Mac was unplugged." }, carryOn: { text: "It can carry on from step 50, with everything it had learned until then.", can: true } };

const share: ShareView = {
  title: "Ready for a job",
  detail: "Your connections can use it. Once you're back, it's all yours within seconds.",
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
  app: { screen: "home", page: "start", advanced: false, version: "0.4.0", jobRunning: false, shareBadge: null, selfTestRunning: false, setup: null, broken: null, ask: null, scripts: { url: "http://127.0.0.1:8791", ready: true, problem: null, install: "pip install '/Applications/PostLab.app/Contents/Resources/python/postlab-0.6.0-py3-none-any.whl[training]'" }, updating: false, update: null },
  network,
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
const row = { id: "j1", model: done.model, dataset: done.dataset, host: done.hostName, createdAt: NOW, status: "Done", tone: "good", step: 100, loss: 0.98, reward: null, curve: curve(100).filter(([step]) => step % 4 === 0).map(([, value]) => value), unfinished: true, isCode: false, isRecipe: false, name: null, running: false } as const;
const friendsJob = { owner: "Priya", model: "Qwen 2.5 · 0.5B", sessionId: "s_9f8e7d", startedAt: NOW, lastActivity: NOW, step: 31, loss: 1.8, memoryGb: 2.1, trained: false };

export const states: Record<string, View> = {
  welcome: on("start", { hosts: [], network: alone }, { screen: "welcome", setup }),
  "welcome, by a link": on("start", { hosts: [], network: { ...alone, asking: { name: "Farid", addsMac: false, problem: null } } }, { screen: "welcome", setup }),
  "welcome, connecting": on("network", { hosts: [], network: { ...alone, waiting: [{ person: "p7", name: "Farid", problem: null }] } }, { screen: "welcome", setup }),
  "welcome, by a Mac link": on("start", { hosts: [], network: { ...alone, asking: { name: "Srujan", addsMac: true, problem: null } } }, { screen: "welcome", setup }),
  "welcome failed": on("start", { hosts: [], network: alone }, { screen: "welcome", setup: { ...setup, problem: "exit code 2", lines: ["error: network unreachable"] } }),
  setup: on("jobs", {}, { screen: "setup", setup }),
  "setup failed": on("jobs", {}, { screen: "setup", setup: { ...setup, problem: "exit code 2", lines: ["error: network unreachable"] } }),
  updating: on("newJob", {}, { updating: true }),
  "update ready": on("newJob", {}, { update: { version: "0.5.1", text: "It installs by itself once you close this window.", can: true } }),
  "update waiting": on("share", { share: { ...share, job: friendsJob } }, { update: { version: "0.5.1", text: "It installs when your friend's job on this Mac is over.", can: false } }),
  broken: on("newJob", {}, { broken: "it's missing its Python files" }),

  start: home,
  "start, scripts can't connect": on("start", {}, { scripts: { ...home.app.scripts, ready: false, problem: "Another program uses the address PostLab needs for scripts." } }),

  "new job": on("newJob", {}),
  "new job, nothing yet": on("newJob", { hosts: [], draft: { ...draft, hostId: null, whyNot: [], dataset: null, missing: "You're not connected with anyone yet." } }),
  "new job, picked by hand": on("newJob", { draft: { ...draft, any: false, custom: true } }),
  "new job, no host free": on("newJob", { hosts: [busy, offline], draft: { ...draft, hostId: null, whyNot: ["Ben's Mac mini: busy with a job", "Studio: offline"], missing: "No Mac can take this job right now." } }),
  "new job, bad dataset": on("newJob", { draft: { ...draft, dataset: { name: `${HTML}.jsonl`, checking: false, ok: false, result: `Line 3: ${HTML}` }, missing: "The dataset has a problem.", problem: "No Mac can take this job right now. See Network for why." } }),
  "new job, custom": on("newJob", { draft: { ...draft, baseModel: "unsloth/Other-bnb-4bit", settings: { steps: 120, batchSize: 2, learningRate: 5e-5, rank: 16 }, custom: true } }),

  "no jobs": on("jobs", {}),
  jobs: on("jobs", { jobs: [{ ...row, id: "j3", dataset: "from a script", name: "first run", isCode: true, status: "Running", running: true, tone: "plain", step: 12, loss: 1.94, curve: curve(12).map(([, value]) => value), unfinished: false }, row, { ...row, id: "j2", dataset: `${HTML}`, status: "Failed", tone: "bad", step: 0, loss: null, curve: [], unfinished: false }] }),
  "job starting": on("jobs", { job: { ...running, status: "Starting…", tone: "plain", progress: "Starting…", step: 0, totalSteps: null, examples: null, points: [], checkpoints: [], firstLoss: null, loss: null, trend: "Too early to tell", trendTone: "plain", tokensPerSecond: null, secondsLeft: null, seconds: null } }, { jobRunning: true }),
  "job running": on("jobs", { job: running }, { jobRunning: true, shareBadge: "On" }),
  "job cancelling": on("jobs", { job: { ...running, cancelling: true, status: "Cancelling…", secondsLeft: null } }, { jobRunning: true }),
  "job downloading": on("jobs", { hosts: [{ ...asha, path: { relay: true, rttMs: 96 } }], job: { ...running, status: "Downloading", progress: "Downloading the adapter: 40%", downloaded: 0.4, notes: ["This goes through a relay, because the two Macs couldn't connect directly. It can take 20 minutes or more.", "The host restarted; resumed from step 25."] } }, { jobRunning: true }),
  "job waiting": on("jobs", { hosts: [{ ...asha, status: "On battery: not taking jobs", tone: "warn", canTakeJobs: false, specs: { ...asha.specs!, onBattery: true } }], job: { ...running, status: "Waiting", tone: "warn", progress: "Waiting at step 62 of 100", tokensPerSecond: null, secondsLeft: null, notes: ["The host Mac was unplugged. Once it's plugged in again, this carries on from step 50 by itself. Keep PostLab open."] } }, { jobRunning: true }),
  "job cut off": on("jobs", { hosts: [{ ...asha, status: "Offline", tone: "bad", advice: null, canTakeJobs: false, specs: null, path: null }], job: { ...running, status: "Waiting", tone: "warn", progress: "Waiting at step 62 of 100", tokensPerSecond: null, secondsLeft: null, notes: ["Can't reach Asha's MacBook right now. This carries on by itself once the connection is back. If that takes more than a minute, the job stops."] } }, { jobRunning: true }),
  "job failed": on("jobs", { hosts: [], job: { ...running, hostId: null, running: false, status: "Failed", tone: "bad", trend: "Going up", trendTone: "warn", failure: { code: "on_battery", text: "The host Mac was unplugged." } } }),
  "job nobody took": on("jobs", { job: { ...running, hostId: null, hostName: "", running: false, status: "Failed", tone: "bad", points: [], failure: { code: "no_mac", text: "No Mac could take this job. Asha's MacBook: busy with a job. Studio: offline." } } }),
  "run waiting for its first step": on("jobs", { job: { ...code, status: "Waiting for its first step", tone: "plain", progress: "Step 0", step: 0, points: [], heldOut: [], checkpoints: [], numbers: [], time: null, saved: [], firstLoss: null, loss: null, tokensPerSecond: null, trend: "Too early to tell", trendTone: "plain" } }, { jobRunning: true }),
  "run getting ready": on("jobs", { job: { ...code, hostId: null, hostName: "", status: "Waiting for its first step", tone: "plain", progress: "Step 0", step: 0, points: [], heldOut: [], checkpoints: [], numbers: [], time: null, saved: [], firstLoss: null, loss: null, tokensPerSecond: null, trend: "Too early to tell", trendTone: "plain" } }, { jobRunning: true }),
  "run waiting for a Mac": on("jobs", { job: { ...code, hostId: null, hostName: "", status: "Waiting for a Mac", tone: "warn", progress: "Waiting at step 0", step: 0, points: [], heldOut: [], checkpoints: [], numbers: [], time: null, saved: [], firstLoss: null, loss: null, tokensPerSecond: null, trend: "Too early to tell", trendTone: "plain", notes: ["No Mac could take this job. Asha's MacBook: has another run of yours. Studio: on battery. This starts by itself once one is free. Keep PostLab open."] } }, { jobRunning: true }),
  "run that needs your Mac too": on("jobs", { job: { ...code, hostId: null, hostName: "", status: "Needs your Mac too", tone: "warn", asksForThisMac: true, progress: "Waiting at step 0", step: 0, points: [], heldOut: [], checkpoints: [], numbers: [], time: null, saved: [], firstLoss: null, loss: null, tokensPerSecond: null, trend: "Too early to tell", trendTone: "plain", notes: ["No Mac could take this job. Studio: not enough memory for this model. Together with your own Mac they have room for it. It will be slow to use meanwhile."] } }, { jobRunning: true }),
  "run that moved": on("jobs", { job: { ...code, moves: [{ step: 40, text: "Moved to Apple M1 Pro at step 40, 6 steps done again. Tiny rounding differences are normal between chips." }], notes: ["Moved to Apple M1 Pro at step 40, 6 steps done again. Tiny rounding differences are normal between chips."] } }, { jobRunning: true }),
  "several runs": on("jobs", { jobs: [{ ...row, id: "j5", name: "lr 1e-4", isCode: true, status: "Waiting for a Mac", tone: "warn", running: true, host: "", step: 0, loss: null, curve: [], unfinished: false }, { ...row, id: "j4", name: "lr 3e-4", isCode: true, status: "Running", tone: "plain", running: true, step: 31, loss: 1.4, unfinished: false }, row] }, { jobRunning: true }),
  "run from code": on("jobs", { job: code }, { jobRunning: true }),
  "run on several Macs": on("jobs", { job: { ...code, team: { text: "2.1× as fast as Asha's MacBook alone, measured over the latest 10 steps.", notes: ["Another Mac would make each step slower: it takes too long to pass the results on."], macs: [teamMac("Asha's MacBook", 34, 4.1), teamMac("Studio", 48, 4.3), teamMac("Farid's Air", 18, 3.9)] } } }, { jobRunning: true }),
  "run of a model split over several Macs": on("jobs", { job: { ...code, team: { text: "Each of these Macs has a part of the model's layers. The others wait for Farid's Air most.", notes: ["Your examples are seen by Asha's MacBook and Studio, which have the first or the last layers. Farid's Air, in between, gets numbers from which a determined owner could guess at them."], macs: [{ ...teamMac("Asha's MacBook", 28, 9.2), layers: "1 to 11 of 40", memoryGb: 3.1 }, { ...teamMac("Farid's Air", 22, 14.8), layers: "12 to 20 of 40", memoryGb: 1.7 }, { ...teamMac("Studio", 50, 8.7), layers: "21 to 40 of 40", memoryGb: 4.6 }] } } }, { jobRunning: true }),
  "run on an older Mac": on("jobs", { job: { ...code, time: null } }, { jobRunning: true }),
  "run that learns from its answers": on("jobs", { job: rewards }, { jobRunning: true }),
  "run that learns from its answers, done": on("jobs", { job: { ...rewards, running: false, done: true, status: "Done", hasAdapter: true, secondsLeft: null, writing: { ...rewards.writing!, step: 62 } } }),
  "run that says no reward": on("jobs", { job: { ...rewards, rewards: null, numbers: numbers(62) } }, { jobRunning: true }),
  "run from a recipe": on("jobs", { job: { ...recipe, resumedFrom: 25 } }, { jobRunning: true }),
  "run cut off": on("jobs", { job: cutOff }),
  "run that can't carry on": on("jobs", { job: { ...cutOff, carryOn: { text: "It can't carry on: its saved state is gone. The Mac deletes it after 24 hours.", can: false } } }),
  "run stopped": on("jobs", { job: { ...cutOff, status: "Stopped by you", tone: "plain", failure: null } }),
  "run done": on("jobs", { hosts: [asha], job: { ...code, running: false, done: true, status: "Done", hasAdapter: true, result: { ...done.result!, text: "Asha's MacBook is free again. It keeps what this run saved for 24 hours, or until you finish." } } }),
  "run done, nothing saved": on("jobs", { hosts: [asha], job: { ...code, running: false, done: true, status: "Done", heldOut: [], saved: [], result: { ...done.result!, canTry: false } } }),
  "job done": on("jobs", { hosts: [holding], job: done }),
  "job finished": on("jobs", { job: { ...done, result: { ...done.result!, text: "Asha's MacBook is free, and this job's data on it is deleted. The adapter on this Mac stays.", reachable: false, canTry: false, finished: true } } }),
  "job can't finish": on("jobs", { hosts: [{ ...holding, status: "Offline" }], job: { ...done, result: { ...done.result!, reachable: false, canTry: false, problem: "Couldn't finish: Asha's MacBook can't be reached right now. See Network for why." } } }),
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

  "nobody yet": on("network", { hosts: [], network: alone }),
  network: on("network", { hosts: [holding, busy, offline] }),
  "nobody yet, no internet": on("network", { hosts: [], network: { ...alone, problem: "This Mac isn't connected to the internet." } }),
  "only waiting": on("network", { hosts: [], network: { ...alone, waiting: [{ person: "p4", name: "Dina", problem: null }] } }),
  "network, all busy": on("network", { hosts: [busy], network: { ...network, invitations: [], waiting: [], people: [ben], idle: 0 } }),
  "link opened": on("start", { network: { ...network, asking: { name: "Farid", addsMac: false, problem: null } } }),
  "link opened, no good": on("network", { network: { ...network, asking: { name: "", addsMac: false, problem: "This link isn't complete. Copy the whole link." } } }),

  "adding a Mac": on("network", { network: { ...network, adding: { link: "https://example.test/connect/#mac1.3qv0b0hT1m0c5dYkQpXw7uJ2sKfL8nRz4aEoVtGiBxM.T7xb2LkQe7YvUa1WcXr5TnB8mJd3HgFoKiEw6RtSyDq.U3J1amFu", until: NOW + 6e5 } } }),
  "several Macs": on("network", { hosts: [holding, busy, offline, mini], network: { ...network, myMacs: [{ host: "h5", person: "p9" }] } }),
  "on another Mac": on("network", { hosts: [asha, busy, offline, mini], network: { ...network, invitations: [], waiting: [], isMain: false, myMacs: [{ host: "h5", person: null }] } }),
  "on another Mac, nobody yet": on("network", { hosts: [mini], network: { ...alone, isMain: false, myMacs: [{ host: "h5", person: null }] } }),
  "becoming one of my Macs": on("network", { hosts: [], network: { ...alone, joining: { person: "p1", name: "Srujan", problem: null } } }),
  "becoming one of my Macs, too late": on("network", { hosts: [], network: { ...alone, joining: { person: "p1", name: "Srujan", problem: "This invitation has ended. Ask Srujan for a new one." } } }),
  "Mac link opened": on("network", { network: { ...network, asking: { name: "Srujan", addsMac: true, problem: null } } }),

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
