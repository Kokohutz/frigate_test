import { useMemo } from "react";
import useSWR from "swr";
import type { Event } from "@/types/event";
import { REVIEW_PADDING, type ReviewSegment } from "@/types/review";

/** Seconds. A sound that goes on may have begun so long before a review item. */
const LONGEST = 600;
/** Milliseconds until there may be more, while a review item goes on. */
const INTERVAL = 10_000;

/**
 * Find the events of what could be heard during a review item, which only knows the names
 * of sounds.
 *
 * @param isNeeded Whether somebody wants to see them
 */
export function useSoundEvents(
  { camera, start_time: start, end_time: end, data: { audio } }: ReviewSegment,
  isNeeded: boolean,
): { events: Event[]; isLoading: boolean } {
  const { data, isLoading } = useSWR<Event[]>(
    isNeeded && audio?.length
      ? [
          "events",
          {
            cameras: camera,
            labels: audio.join(","),
            after: start - LONGEST,
            before: end ? end + REVIEW_PADDING : undefined,
            include_thumbnails: 0,
            limit: 1000,
          },
        ]
      : null,
    { refreshInterval: end ? 0 : INTERVAL },
  );
  const events = useMemo(
    () =>
      (data ?? []).filter(
        (event) =>
          event.data.type === "audio" &&
          (event.end_time ?? Infinity) >= start - REVIEW_PADDING,
      ),
    [data, start],
  );
  return { events, isLoading };
}
