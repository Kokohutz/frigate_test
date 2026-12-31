import type { MessageRule } from "@/types/messages";
import type { ReviewSegment } from "@/types/review";

type Named = { id: string; sub_label?: string | null; data?: object };

/**
 * Put a name to some of the objects in what the server has answered before.
 *
 * @param scores - How certain it is for those who didn't get it from somebody
 */
export function withNamedObjects(
  data: unknown,
  ids: Set<string>,
  name: string,
  scores: Record<string, number> = {},
): unknown {
  if (!Array.isArray(data)) {
    return data;
  }

  return data.map((item: unknown) => {
    if (Array.isArray(item)) {
      return withNamedObjects(item, ids, name, scores);
    }

    const object = item as Named;

    if (!ids.has(object?.id)) {
      return item;
    }

    const sub_label_score = name ? (scores[object.id] ?? 1) : null;
    return {
      ...object,
      sub_label: name || null,
      data: { ...object.data, sub_label_score },
    };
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

/** Whether both are the same name. Nobody is two because of a capital letter. */
export function isSameName(one: string, other: string): boolean {
  return one.trim().toLowerCase() === other.trim().toLowerCase();
}

/** Call somebody something else in a rule for messages, if it's about them. */
export function withNewName(
  rule: MessageRule,
  name: string,
  newName: string,
): MessageRule {
  if (!rule.names.some((other) => isSameName(other, name))) {
    return rule;
  }

  const names = rule.names.map((other) =>
    isSameName(other, name) ? newName : other,
  );
  return { ...rule, names: [...new Set(names)] };
}
