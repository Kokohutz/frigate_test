import { useCallback, useMemo, useState } from "react";
import useSWR from "swr";
import useSWRInfinite from "swr/infinite";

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
 */
export function useSightings(label: string, name: string) {
  // nothing should move any more once somebody has scrolled down
  const who = `${label}/${name}`;
  const [movedDown, setMovedDown] = useState<string | null>(null);
  const isAtTop = movedDown !== who;
  const { data, error, isLoading, setSize, mutate } = useSWRInfinite<Page>(
    (index, last: Page | null) => {
      if (index === 0) {
        return ["names/sightings", { label, name, limit: PAGE }];
      }

      return last?.next
        ? ["names/sightings", { label, name, limit: PAGE, before: last.next }]
        : null;
    },
    {
      refreshInterval: isAtTop ? INTERVAL : 0,
      revalidateFirstPage: isAtTop,
      revalidateOnFocus: isAtTop,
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
    more,
    refresh,
    remove,
  };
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
