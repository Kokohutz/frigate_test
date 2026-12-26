import type { DetectionWorkers, SecondLookProgress } from "@/types/stats";

/** Devices do the interesting part, so they get the color. */
export const DEVICE_COLOR = "#5C7CFA";
export const SERVER_COLOR = "#8A8F98";

/** @param rate In pictures a second. */
export function formatRate(rate: number, language: string): string {
  return rate.toLocaleString(language, {
    maximumFractionDigits: rate < 10 ? 1 : 0,
  });
}

/** Writes down how long it takes to look for objects in a picture. */
export function formatInferenceTime(milliseconds: number): string {
  return milliseconds < 10
    ? milliseconds.toFixed(1)
    : String(Math.round(milliseconds));
}

/** How many pictures a second are searched, no matter by whom. */
export function getRate({ server_rate, devices }: DetectionWorkers): number {
  return devices.reduce((sum, { rate }) => sum + rate, server_rate);
}

/** How many recordings nobody has checked yet. */
export function countLeft({ cameras }: SecondLookProgress): number {
  return Object.values(cameras).reduce(
    (sum, { done, total }) => sum + total - done,
    0,
  );
}

/** How many devices check recordings. Pages that are closed by now may still be listed. */
export function countHelpers(
  progress: SecondLookProgress | undefined,
  workers: DetectionWorkers | undefined,
): number {
  const pages = new Set(workers?.devices.map(({ page }) => page));
  return new Set(
    progress?.active.map(({ page }) => page).filter((page) => pages.has(page)),
  ).size;
}
