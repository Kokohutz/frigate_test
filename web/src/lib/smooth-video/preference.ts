/** Whether this device should show videos smoother than cameras send them. */
const STORAGE_KEY = "smooth-video";
const listeners = new Set<() => void>();

const notify = () => listeners.forEach((listener) => listener());

// another tab of the same device
window.addEventListener("storage", ({ key }) => {
  if (key === STORAGE_KEY) {
    notify();
  }
});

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
