import type { FrigateConfig } from "@/types/frigateConfig";

/** Tells whether pictures can be sent to Frigate+, which local mode prevents. */
export function canSendToPlus(config?: FrigateConfig): boolean {
  return Boolean(config?.plus?.enabled && !config.local_mode);
}
