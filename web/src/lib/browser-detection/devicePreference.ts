/**
 * Whether this device should detect, and also help the server with it.
 *
 * It does so on its own, unless that could cost its owner something. Everyone can
 * decide otherwise for their own device.
 */

export type DevicePreference = "on" | "off" | null;

/** Why this device doesn't start on its own. */
export type HoldReason = "battery" | "data";

const STORAGE_KEY = "browser-detection";
const HELP_STORAGE_KEY = "browser-detection-help";
/** For tests on machines without a GPU, which the browser then simulates. */
const SOFTWARE_GPU_KEY = "browser-detection-software-gpu";
const LOW_BATTERY = 0.2;

interface Battery extends EventTarget {
  readonly charging: boolean;
  readonly level: number;
}

/** What only some browsers tell. */
type InformativeNavigator = Navigator & {
  getBattery?: () => Promise<Battery>;
  connection?: EventTarget & { saveData?: boolean; type?: string };
};

const { connection } = navigator as InformativeNavigator;
const listeners = new Set<() => void>();
let battery: Battery | null = null;

function notify(): void {
  listeners.forEach((listener) => listener());
}

void (navigator as InformativeNavigator)
  .getBattery?.()
  .then((found) => {
    battery = found;
    found.addEventListener("chargingchange", notify);
    found.addEventListener("levelchange", notify);
    notify();
  })
  .catch(() => undefined);
connection?.addEventListener?.("change", notify);
// another tab of the same device
window.addEventListener("storage", ({ key }) => {
  if (key === STORAGE_KEY || key === HELP_STORAGE_KEY) {
    notify();
  }
});

export function subscribeDevicePreference(listener: () => void): () => void {
  listeners.add(listener);
  return () => listeners.delete(listener);
}

export function getDevicePreference(): DevicePreference {
  const value = localStorage.getItem(STORAGE_KEY);
  return value === "on" || value === "off" ? value : null;
}

export function setDevicePreference(preference: DevicePreference): void {
  if (preference === null) {
    localStorage.removeItem(STORAGE_KEY);
  } else {
    localStorage.setItem(STORAGE_KEY, preference);
  }

  notify();
}

export function getHelpPreference(): boolean {
  return localStorage.getItem(HELP_STORAGE_KEY) !== "off";
}

export function setHelpPreference(isOn: boolean): void {
  localStorage.setItem(HELP_STORAGE_KEY, isOn ? "on" : "off");
  notify();
}

/** Not every browser tells. */
export function isOnBattery(): boolean {
  return battery !== null && !battery.charging;
}

export function getHoldReason(): HoldReason | null {
  if (battery && isOnBattery() && battery.level < LOW_BATTERY) {
    return "battery";
  }

  return connection?.saveData || connection?.type === "cellular"
    ? "data"
    : null;
}

export function allowsSoftwareGpu(): boolean {
  return localStorage.getItem(SOFTWARE_GPU_KEY) === "true";
}
