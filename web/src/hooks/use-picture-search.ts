import { useSyncExternalStore } from "react";
import useSWR from "swr";
import { useHelpObstacle } from "@/hooks/use-help-obstacle";
import { useIsAdmin } from "@/hooks/use-is-admin";
import { useServerHelp } from "@/hooks/use-server-help";
import { PAGE_ID } from "@/lib/browser-detection/serverLink";
import { pictureWork } from "@/lib/picture-search/pictureWork";
import type { PictureSearchState } from "@/types/pictureSearch";

/** How often to ask how far it is, in milliseconds. */
const BUSY_INTERVAL = 5000;
const QUIET_INTERVAL = 30_000;

/** How many pictures words can find by now. For admins only. */
export function usePictureSearch(): PictureSearchState | null | undefined {
  const isAdmin = useIsAdmin();
  const { data, error } = useSWR<PictureSearchState>(
    isAdmin ? "picture_search" : null,
    {
      refreshInterval: (state) =>
        // somebody may just have turned it on
        state?.enabled && state.waiting === 0 ? QUIET_INTERVAL : BUSY_INTERVAL,
    },
  );
  return isAdmin ? (data ?? (error ? null : undefined)) : null;
}

/** Who looks at pictures at the moment, and what this device could do about it. */
export function usePictureLookers(state: PictureSearchState) {
  const { obstacle, letHelp } = useHelpObstacle();
  const { hasTime } = useServerHelp();
  const work = useSyncExternalStore(
    pictureWork.subscribe,
    pictureWork.getState,
  );

  return {
    /** Phones never do it, as the model is too large for them. */
    canHelp: hasTime,
    isWorking: work.status === "looking" || work.status === "loading",
    others: state.active.filter((page) => page !== PAGE_ID).length,
    isAtModal: state.lent > 0,
    obstacle: obstacle ?? (work.status === "failed" ? "failed" : null),
    letHelp,
    retry: () => pictureWork.retry(),
  } as const;
}
