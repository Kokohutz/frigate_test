/** Whether this device should show videos smoother than cameras send them. */
import { CrashWatch } from "@/lib/gpu/crashWatch";

const STORAGE_KEY = "smooth-video";
const CAREFUL_KEY = "smooth-video-careful";
const listeners = new Set<() => void>();

const notify = () => listeners.forEach((listener) => listener());

// another tab of the same device
window.addEventListener("storage", ({ key }) => {
  if (key === STORAGE_KEY) {
    notify();
  }
});

/** Knows whether this has been too much for the page. */
export const smoothWatch = new CrashWatch("smooth-video");

/** Whether to take less of the GPU, as more was too much for it. */
export const isSmoothCareful = (): boolean =>
  localStorage.getItem(CAREFUL_KEY) === "yes";

/** It was too much, so leave it off until somebody wants it again. */
export function calmDownSmooth(): void {
  localStorage.setItem(CAREFUL_KEY, "yes");
  setSmoothPreference(false);
}

export function subscribeSmoothPreference(listener: () => void): () => void {
  listeners.add(listener);
  return () => listeners.delete(listener);
}

/** Null as long as nobody has decided. */
export function getSmoothPreference(): boolean | null {
  const value = localStorage.getItem(STORAGE_KEY);
  return value === null ? null : value === "on";
}

export function setSmoothPreference(isOn: boolean): void {
  localStorage.setItem(STORAGE_KEY, isOn ? "on" : "off");
  notify();
}

if (smoothWatch.hasCrashed) {
  calmDownSmooth();
}
