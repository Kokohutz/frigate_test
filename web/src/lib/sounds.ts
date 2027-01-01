import type { FrigateConfig } from "@/types/frigateConfig";

/** The server recognizes these by their rhythm alone. */
const WITHOUT_MODEL = ["co_alarm"];

/** Whether there's any sound that somebody else has to recognize for the server. */
export function hasSounds(config: FrigateConfig | undefined): boolean {
  return Object.values(config?.cameras ?? {}).some(
    ({ sounds }) =>
      sounds?.enabled &&
      sounds.listen.some((sound) => !WITHOUT_MODEL.includes(sound)),
  );
}
