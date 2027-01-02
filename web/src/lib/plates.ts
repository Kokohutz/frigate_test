import type { FrigateConfig } from "@/types/frigateConfig";

/** Which objects have a license plate, the same as in frigate/plates/worklist.py. */
const LABELS = new Set([
  ...["car", "vehicle", "truck", "van", "bus", "school_bus", "garbage_truck"],
  ...["motorcycle", "rickshaw"],
]);

export function hasPlate(label: string): boolean {
  return LABELS.has(label);
}

/** Get the kinds of objects with a license plate that cameras look for, sorted. */
export function getVehicles(config: FrigateConfig | undefined): string[] {
  const labels = Object.values(config?.cameras ?? {})
    .filter(({ enabled, detect }) => enabled && detect.enabled)
    .flatMap(({ objects }) => objects.track.filter(hasPlate));
  return [...new Set(labels)].sort();
}

/** Whether any camera looks for something that has a license plate. */
export function looksForVehicles(config: FrigateConfig): boolean {
  return getVehicles(config).length > 0;
}

/** Whether plates are read at any camera. */
export function readsPlates(config: FrigateConfig | undefined): boolean {
  return Object.values(config?.cameras ?? {}).some(
    ({ plates }) => plates?.enabled,
  );
}
