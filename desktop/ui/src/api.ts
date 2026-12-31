// The page's only way to the rest of PostLab. It shows what the core sends, and asks for actions.
import { invoke } from "@tauri-apps/api/core";
import { listen } from "@tauri-apps/api/event";
import { useSyncExternalStore } from "react";
import type { Action, AnswersView, LogName, Part } from "./core";

/** Every part by its name, as the core sent it last. */
export type View = { [P in Part as P["part"]]: P["view"] };

let view: Partial<View> = {};
const watchers = new Set<() => void>();

function put(part: Part) {
  view = { ...view, [part.part]: part.view };
  for (const changed of watchers) changed();
}

export async function connect() {
  const newer = new Set<string>();
  await listen<Part>("part", ({ payload }) => {
    newer.add(payload.part);
    put(payload);
  });
  // An event that came in the meantime is newer than this answer.
  for (const part of await invoke<Part[]>("view")) if (!newer.has(part.part)) put(part);
}

function subscribe(changed: () => void) {
  watchers.add(changed);
  return () => watchers.delete(changed);
}

const PARTS: Record<Part["part"], true> = { app: true, network: true, hosts: true, jobs: true, job: true, chat: true, share: true };
const complete = (v: Partial<View>): v is View => Object.keys(PARTS).every((part) => part in v);

/** Null until the core has sent everything. */
export function useView(): View | null {
  const now = useSyncExternalStore(subscribe, () => view);
  return complete(now) ? now : null;
}

let last: Promise<unknown> = Promise.resolve();

/** One after another, in the order they were asked for. Rejects with a sentence to show. */
export function act(action: Action): Promise<void> {
  const next = last.then(() => invoke<void>("act", { action }));
  last = next.catch(() => {});
  return next;
}

export const saveAdapter = (id: string) => invoke<string | null>("save_adapter", { id });
export const showJob = (id: string) => invoke<void>("show_job", { id });
export const showLog = () => invoke<void>("show_log");
export const updateNow = () => invoke<void>("update_now");
export const copyText = (text: string) => invoke<void>("copy_text", { text });
/** The newest that still works, or a new one. */
export const copyInviteLink = () => invoke<void>("copy_invite_link");
/** Makes one and copies it. Null: without an end, and for everybody. */
export const newInviteLink = (days: number | null, places: number | null) => invoke<void>("new_invite_link", { days, places });
/** Some of the answers a run learned from, at one step or the newest. */
export const answersOf = (id: string, step: number | null) => invoke<AnswersView>("answers", { id, step });
export const logTail = (name: LogName) => invoke<string>("log_tail", { name });
