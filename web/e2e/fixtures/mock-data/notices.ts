import type { Notice } from "../../../src/types/notice";

/** Local mode keeps the pictures from a detector on the internet. */
export function blockedDetector(detector: string): Notice {
  const since = Date.now() / 1000 - 60;

  return {
    id: `detector_blocked:${detector}`,
    kind: "detector_blocked",
    severity: "error",
    category: "detector",
    scope: detector,
    params: { detector },
    link: "/settings?page=localMode",
    first_seen: since,
    last_seen: since,
    count: 1,
    acknowledgeable: false,
    acknowledged_at: null,
    muted_at: null,
  };
}
