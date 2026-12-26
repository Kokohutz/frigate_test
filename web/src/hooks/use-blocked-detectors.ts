import type { Notice } from "@/types/notice";
import { useNotices } from "./use-notices";

/** Those on the internet, which get no pictures while local mode is on. */
export function useBlockedDetectors(): Notice[] {
  const { notices } = useNotices(false);

  return notices?.filter(({ kind }) => kind === "detector_blocked") ?? [];
}
