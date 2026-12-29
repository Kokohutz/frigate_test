import type { ReviewSegment } from "@/types/review";

type Named = { id: string; sub_label?: string | null; data?: object };

/** Put a name to some of the objects in what the server has answered before. */
export function withNamedObjects(
  data: unknown,
  ids: Set<string>,
  name: string,
): unknown {
  if (!Array.isArray(data)) {
    return data;
  }

  return data.map((item: unknown) => {
    if (Array.isArray(item)) {
      return withNamedObjects(item, ids, name);
    }

    const object = item as Named;
    return ids.has(object?.id)
      ? {
          ...object,
          sub_label: name || null,
          data: { ...object.data, sub_label_score: name ? 1 : null },
        }
      : item;
  });
}

/** Put a name to the review items that these objects are part of. */
export function withNamedReviews(
  data: unknown,
  ids: Set<string>,
  name: string,
): unknown {
  // which name has to go is something that only the server knows
  if (!Array.isArray(data) || !name) {
    return data;
  }

  return (data as ReviewSegment[]).map((review) =>
    review.data?.detections?.some((id) => ids.has(id))
      ? {
          ...review,
          data: {
            ...review.data,
            sub_labels: [...new Set([...(review.data.sub_labels ?? []), name])],
          },
        }
      : review,
  );
}

/** The names of those who were there. The logo of a parcel service isn't one. */
export function namesOf(
  { data }: Pick<ReviewSegment, "data">,
  logos: string[] = [],
): string[] {
  return (data.sub_labels ?? []).filter((name) => !logos.includes(name));
}
