import axios from "axios";

/**
 * A single config update: the key path as separate segments (so names that
 * contain dots are not split) and the value to set. `null` deletes the key.
 */
export type ConfigUpdate = [path: string[], value: unknown];

/**
 * Persist config updates via PUT /api/config/set.
 *
 * The endpoint only accepts a nested `config_data` object (or a query string);
 * unknown body fields such as `{ path, value }` are ignored and the request is
 * rejected with 400 "No configuration data provided". All updates are sent in
 * one request so they are applied atomically under the config file lock.
 */
export async function putConfigUpdates(
  updates: ConfigUpdate[],
  requiresRestart = true,
) {
  const configData: Record<string, unknown> = {};

  updates.forEach(([path, value]) => {
    if (value === undefined || path.length === 0) return;
    let cursor = configData;
    path.slice(0, -1).forEach((segment) => {
      const next = cursor[segment];
      if (typeof next !== "object" || next === null || Array.isArray(next)) {
        cursor[segment] = {};
      }
      cursor = cursor[segment] as Record<string, unknown>;
    });
    cursor[path[path.length - 1]] = value;
  });

  if (Object.keys(configData).length === 0) return;

  return axios.put("config/set", {
    requires_restart: requiresRestart ? 1 : 0,
    config_data: configData,
  });
}

/** Fields /api/config adds to each detection model that are not config. */
const COMPUTED_MODEL_KEYS = [
  "colormap",
  "all_attributes",
  "non_logo_attributes",
  "plus",
];

export type DetectionModelEntry = Record<string, unknown> & {
  scene: string;
  devices?: string[];
};

/** "edgetpu:usb" -> { type: "edgetpu", device: "usb" } */
export function parseModelDevice(entry: string): {
  type: string;
  device: string;
} {
  const i = entry.indexOf(":");
  return i < 0
    ? { type: entry, device: "" }
    : { type: entry.slice(0, i), device: entry.slice(i + 1) };
}

export function formatModelDevice(type: string, device?: string): string {
  return device?.trim() ? `${type}:${device.trim()}` : type;
}

/**
 * Detection models are one list in the config (`models:`), and config/set
 * replaces a list as a whole. Read the current list fresh, let the caller
 * change it, and write it back without the fields the API computes.
 */
export async function updateDetectionModels(
  mutate: (models: DetectionModelEntry[]) => DetectionModelEntry[],
) {
  const { data } = await axios.get("config");
  const models: DetectionModelEntry[] = (data?.models ?? []).map(
    (model: DetectionModelEntry) => {
      const copy = { ...model };
      COMPUTED_MODEL_KEYS.forEach((key) => delete copy[key]);
      return copy;
    },
  );
  return putConfigUpdates([[["models"], mutate(models)]]);
}
