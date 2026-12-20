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
