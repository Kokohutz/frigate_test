/** Lets anything open the one dialog that says how the GPU can be used. */
import { GpuTrouble } from "./trouble";

let trouble: GpuTrouble | null = null;
const listeners = new Set<() => void>();

export const getGpuHelp = (): GpuTrouble | null => trouble;

export function subscribeGpuHelp(listener: () => void): () => void {
  listeners.add(listener);
  return () => listeners.delete(listener);
}

/** @param next What the dialog is about, null to close it */
export function showGpuHelp(next: GpuTrouble | null): void {
  trouble = next;
  listeners.forEach((listener) => listener());
}
