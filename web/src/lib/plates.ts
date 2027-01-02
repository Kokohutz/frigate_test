import type { FrigateConfig } from "@/types/frigateConfig";

/** Which objects have a license plate, the same as in frigate/plates/worklist.py. */
const LABELS = new Set([
  ...["car", "vehicle", "truck", "van", "bus", "school_bus", "garbage_truck"],
  ...["motorcycle", "rickshaw"],
]);

export function hasPlate(label: string): boolean {
  return LABELS.has(label);
}

/** Whether any camera looks for something that has a license plate. */
export function looksForVehicles(config: FrigateConfig): boolean {
  return Object.values(config.cameras).some(
    ({ enabled, detect, objects }) =>
      enabled && detect.enabled && objects.track.some(hasPlate),
  );
}

/** Whether plates are read at any camera. */
export function readsPlates(config: FrigateConfig | undefined): boolean {
  return Object.values(config?.cameras ?? {}).some(
    ({ plates }) => plates?.enabled,
  );
}
