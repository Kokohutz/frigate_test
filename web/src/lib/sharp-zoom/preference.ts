/** Whether this device should draw pictures sharper while they're enlarged. */
import { CrashWatch } from "@/lib/gpu/crashWatch";

const STORAGE_KEY = "sharp-zoom";
const listeners = new Set<() => void>();

const notify = () => listeners.forEach((listener) => listener());

// another tab of the same device
window.addEventListener("storage", ({ key }) => {
  if (key === STORAGE_KEY) {
    notify();
  }
});

/** Knows whether this has been too much for the page. */
export const sharpWatch = new CrashWatch("sharp-zoom");

export function subscribeSharpPreference(listener: () => void): () => void {
  listeners.add(listener);
  return () => listeners.delete(listener);
}

export const isSharpWanted = (): boolean =>
  localStorage.getItem(STORAGE_KEY) !== "off";

export function setSharpWanted(isWanted: boolean): void {
  localStorage.setItem(STORAGE_KEY, isWanted ? "on" : "off");
  notify();
}

if (sharpWatch.hasCrashed) {
  setSharpWanted(false);
}
