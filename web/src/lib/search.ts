/** Tells who can find tracked objects by words, and by what looks similar. */
import type { FrigateConfig } from "@/types/frigateConfig";

/** Devices and Modal tell what pictures show, and the server only compares. */
export function searchesWithDevices(
  config: FrigateConfig | undefined,
): boolean {
  return config?.picture_search?.enabled ?? false;
}

/** Whether there's any way to search by words. */
export function canSearchByWords(config: FrigateConfig | undefined): boolean {
  return (
    searchesWithDevices(config) || (config?.semantic_search?.enabled ?? false)
  );
}
