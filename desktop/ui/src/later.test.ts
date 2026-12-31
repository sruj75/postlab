import { afterEach, beforeEach, expect, test, vi } from "vitest";
import { later } from "./later";

beforeEach(() => void vi.useFakeTimers());
afterEach(() => void vi.useRealTimers());

test("a slider is saved once, when it rests", () => {
  const saved: number[] = [];
  const limit = later((percent: number) => saved.push(percent), 800);
  [70, 65, 60].forEach(limit.set);
  vi.advanceTimersByTime(700);
  expect(saved).toEqual([]);
  vi.advanceTimersByTime(200);
  expect(saved).toEqual([60]);
  limit.now(); // nothing waits any more
  expect(saved).toEqual([60]);
});

// On GitHub's Macs, 2026-12-31: whoever left the page within 0.8 s lost what they had set.
test("whoever leaves the page before that loses nothing", () => {
  const saved: number[] = [];
  const limit = later((percent: number) => saved.push(percent), 800);
  limit.set(30);
  limit.now();
  vi.advanceTimersByTime(2000);
  expect(saved).toEqual([30]);
});
