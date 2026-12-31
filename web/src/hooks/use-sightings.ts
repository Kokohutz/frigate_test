import { useCallback, useMemo, useState } from "react";
import useSWR from "swr";
import useSWRInfinite from "swr/infinite";
import type { Who } from "@/lib/people";

/** Somebody or something that was in the picture of a camera for a while. */
export type Sighting = {
  id: string;
  label: string;
  camera: string;
  start_time: number;
  /** Null while they are still there. */
  end_time: number | null;
  has_clip: boolean;
  has_snapshot: boolean;
  /**
   * How certain the name is. Somebody has given it at 1, and below that, they got it by
   * themselves. Null if there's no name, or if nobody knows.
   */
  score?: number | null;
};

type Page = {
  /** How many there are altogether. */
  total: number;
  /** What to ask for next, unless this is the end. */
  next: number | null;
  sightings: Sighting[];
};

/** How many to ask for at once. */
const PAGE = 60;

/** How often to look for new ones, in milliseconds. */
const INTERVAL = 30_000;

/**
 * When somebody was seen, the last time first.
 *
 * @param name - Who, or nothing for all those that nobody has named yet.
 * @param isPaused - Whether everything has to stay as it is, as somebody is busy with it.
 */
export function useSightings(label: string, name: string, isPaused = false) {
  // nothing should move any more once somebody has scrolled down
  const who = `${label}/${name}`;
  const [movedDown, setMovedDown] = useState<string | null>(null);
  const isFresh = movedDown !== who && !isPaused;
  const query = { label, name, limit: PAGE };
  const { data, error, isLoading, setSize, mutate } = useSWRInfinite<Page>(
    (index, last: Page | null) => {
      if (index === 0) {
        return ["names/sightings", query];
      }

      return last?.next
        ? ["names/sightings", { ...query, before: last.next }]
        : null;
    },
    {
      refreshInterval: isFresh ? INTERVAL : 0,
      revalidateFirstPage: isFresh,
      revalidateOnFocus: isFresh,
    },
  );
  const sightings = useMemo(
    () => data?.flatMap((page) => page.sightings) ?? [],
    [data],
  );

  const more = useCallback(() => {
    setMovedDown(who);
    void setSize((size) => size + 1);
  }, [who, setSize]);

  const refresh = useCallback(() => void mutate(), [mutate]);

  /** Leave some of them out, as they aren't called that any more. */
  const remove = useCallback(
    (ids: ReadonlySet<string>) =>
      void mutate(
        (pages) => {
          const isGone = ({ id }: Sighting) => ids.has(id);
          const count = pages?.flatMap(({ sightings }) =>
            sightings.filter(isGone),
          ).length;

          return pages?.map(({ total, next, sightings }) => ({
            total: total - (count ?? 0),
            next,
            sightings: sightings.filter((sighting) => !isGone(sighting)),
          }));
        },
        { revalidate: false },
      ),
    [mutate],
  );

  return {
    sightings,
    total: data?.[0]?.total ?? 0,
    isLoading,
    hasFailed: !!error && !data,
    hasMore: !!data?.at(-1)?.next,
    /** Whether nobody minds if something new comes in. */
    isFresh,
    more,
    refresh,
    remove,
  };
}

/** As many as the server hands out at once. */
const MAX_PAGE = 200;

/** Where somebody was recognized without anybody saying who it is, the last time first. */
export function useRecognized({ label, name }: Who) {
  const { data, error } = useSWR<Page>(
    ["names/sightings", { label, name, limit: MAX_PAGE, by_itself: true }],
    // somebody is going through them
    { revalidateOnFocus: false, revalidateOnReconnect: false },
  );
  return { sightings: data?.sightings, hasFailed: !!error && !data };
}

/**
 * How often somebody was recognized without anybody saying who it is.
 *
 * @param who Null if nobody wants to know that
 * @returns null if that can't be told, and undefined until it's known
 */
export function useRecognizedCount(who: Who | null): number | null | undefined {
  const { data, error } = useSWR<Page>(
    who && [
      "names/sightings",
      { label: who.label, name: who.name, limit: 1, by_itself: true },
    ],
  );

  return who ? (data?.total ?? (error ? null : undefined)) : null;
}

/** How many people nobody has named yet. */
export function useStrangerCount(isWanted = true): number | undefined {
  const { data } = useSWR<Page>(
    isWanted
      ? ["names/sightings", { label: "person", name: "", limit: 1 }]
      : null,
    { refreshInterval: INTERVAL },
  );
  return data?.total;
}
