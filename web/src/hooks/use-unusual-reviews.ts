import { useEffect, useMemo, useState } from "react";
import { getWsTopicValue, subscribeWsTopic } from "@/api/ws";
import { useHabits } from "@/hooks/use-habits";
import { isWanted, unusualIn } from "@/lib/unusual";
import { ReviewFilter, ReviewSegment } from "@/types/review";
import { FrigateReview } from "@/types/ws";

/**
 * Get the review items with something unusual.
 *
 * @param reviews All that the page has loaded
 * @param filter Which ones it wants
 * @returns Those, undefined as long as they aren't known, and how many there are that
 *     the page hasn't loaded yet
 */
export function useUnusualReviews(
  reviews: ReviewSegment[] | undefined,
  filter: ReviewFilter | undefined,
) {
  const { normal } = useHabits();
  const [news, setNews] = useState<ReviewSegment[]>([]);

  useEffect(
    () =>
      subscribeWsTopic("reviews", () => {
        const { after } = JSON.parse(
          getWsTopicValue("reviews") as string,
        ) as FrigateReview;

        if (after.data.unusual?.length) {
          setNews((news) => [
            ...news.filter(({ id }) => id !== after.id),
            after,
          ]);
        }
      }),
    [],
  );

  const items = useMemo(
    () =>
      normal && reviews?.filter((item) => unusualIn(item, normal).length > 0),
    [reviews, normal],
  );
  const newCount = useMemo(() => {
    const known = new Set(reviews?.map(({ id }) => id));
    return news.filter(
      (item) =>
        !known.has(item.id) &&
        isWanted(item, filter ?? {}) &&
        unusualIn(item, normal).length > 0,
    ).length;
  }, [reviews, filter, news, normal]);

  return { items, newCount };
}
