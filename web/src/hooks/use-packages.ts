import { useSyncExternalStore } from "react";
import useSWR from "swr";
import { useHelpObstacle } from "@/hooks/use-help-obstacle";
import { useIsAdmin } from "@/hooks/use-is-admin";
import { useServerHelp } from "@/hooks/use-server-help";
import { PAGE_ID } from "@/lib/browser-detection/serverLink";
import { packageWork } from "@/lib/package-recognition/packageWork";
import type { PackagesState } from "@/types/packages";

/** How often to ask how far it is, in milliseconds. */
const BUSY_INTERVAL = 5000;
const QUIET_INTERVAL = 30_000;

/** How far noticing packages has got. For admins only. */
export function usePackagesState(): PackagesState | null | undefined {
  const isAdmin = useIsAdmin();
  const { data, error } = useSWR<PackagesState>(isAdmin ? "packages" : null, {
    refreshInterval: (state) =>
      // somebody may just have turned it on
      state?.enabled && state.waiting === 0 ? QUIET_INTERVAL : BUSY_INTERVAL,
  });
  return isAdmin ? (data ?? (error ? null : undefined)) : null;
}

/** Who checks visits at the moment, and what this device could do about it. */
export function usePackageFinders(state: PackagesState) {
  const { obstacle, letHelp } = useHelpObstacle();
  const { hasTime } = useServerHelp();
  const work = useSyncExternalStore(
    packageWork.subscribe,
    packageWork.getState,
  );

  return {
    /** Phones never do it, as the model is too large for them. */
    canHelp: hasTime,
    isWorking: work.status === "looking" || work.status === "loading",
    others: state.active.filter((page) => page !== PAGE_ID).length,
    isAtModal: state.lent > 0,
    obstacle: obstacle ?? (work.status === "failed" ? "failed" : null),
    letHelp,
    retry: () => packageWork.retry(),
  } as const;
}
