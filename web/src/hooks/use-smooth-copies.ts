import { useEffect, useMemo, useRef } from "react";
import useSWR from "swr";
import { useIsAdmin } from "@/hooks/use-is-admin";
import { FrigateConfig } from "@/types/frigateConfig";
import { SmoothCopies } from "@/types/modal";

const BUSY_INTERVAL = 2000;
/** While it only waits, for a batch or for money. */
const WAITING_INTERVAL = 10_000;

function getInterval(copies?: SmoothCopies) {
  const waiting = Object.values(copies?.clips ?? {}).filter(
    ({ status }) => status === "waiting",
  );

  if (waiting.length === 0) {
    return 0;
  }

  return waiting.some(({ progress }) => progress !== null)
    ? BUSY_INTERVAL
    : WAITING_INTERVAL;
}

/** The exports that get a copy with 60 pictures per second, for admins. */
export function useSmoothCopies() {
  const isAdmin = useIsAdmin();
  const { data: config } = useSWR<FrigateConfig>("config", {
    revalidateOnFocus: false,
  });
  const isPossible =
    isAdmin && !config?.local_mode && (config?.modal?.enabled ?? false);

  return useSWR<SmoothCopies>(isPossible ? "modal/clips" : null, {
    // A new function each time: after a zero, SWR only asks one again if it's another
    refreshInterval: (copies) => getInterval(copies),
  });
}

/** Calls back when a copy is ready, or won't be made. */
export function useFinishedSmoothCopies(onFinished: () => void) {
  const { data } = useSmoothCopies();
  const waiting = useMemo(
    () =>
      data &&
      Object.keys(data.clips).filter(
        (id) => data.clips[id].status === "waiting",
      ),
    [data],
  );
  const before = useRef<string[]>([]);

  useEffect(() => {
    if (!waiting) {
      return;
    }

    if (before.current.some((id) => !waiting.includes(id))) {
      onFinished();
    }

    before.current = waiting;
  }, [waiting, onFinished]);
}
