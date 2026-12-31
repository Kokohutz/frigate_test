/** What's asked about people without a name, so that nothing jumps while somebody answers. */
import type { Suggestion } from "@/types/people";

/** A question that stays the same one, even if there are more pictures by now. */
export type Question = Suggestion & { key: string };

/** A question that somebody has answered, and all that were on the screen until then. */
export type Answered = { question: Question; shown: Question[] };

function hasSamePicture(one: Suggestion, other: Suggestion): boolean {
  const ids = new Set(one.sightings.map(({ id }) => id));
  return other.sightings.some(({ id }) => ids.has(id));
}

function isSame(one: Suggestion, other: Suggestion): boolean {
  return one.name || other.name
    ? one.name === other.name
    : hasSamePicture(one, other);
}

/**
 * Put in order what's asked. Whatever is on the screen already stays where it is, as
 * somebody may just be about to answer it.
 *
 * @param shown - What's on the screen
 * @param fresh - What there is to ask by now, the most frequent ones first
 */
export function arrange(shown: Question[], fresh: Suggestion[]): Question[] {
  const left = [...fresh];
  const kept = shown.flatMap(({ key, ...old }) => {
    const index = left.findIndex((one) => isSame(old, one));
    return index === -1 ? [] : [{ ...left.splice(index, 1)[0], key }];
  });

  const keys = new Set(kept.map(({ key }) => key));

  for (const one of left) {
    // two can come out of what seemed to be a single person
    const key =
      one.name ?? one.sightings.find(({ id }) => !keys.has(id))?.id ?? "";
    keys.add(key);
    kept.push({ ...one, key });
  }

  return kept;
}

/** Find the answer that somebody has taken back, as the same is asked again. */
export function findUndone(
  answered: Answered[],
  fresh: Suggestion[],
): Answered | undefined {
  return answered.find(({ question }) =>
    fresh.some((one) => isSame(question, one) && hasSamePicture(question, one)),
  );
}

/**
 * Choose the pictures that tell the most about whether it's always the same person. They
 * are from as different moments as possible, and those on the screen stay there.
 *
 * @param shown - The pictures that are on the screen, by their ids
 * @param ids - All of them, the best one first
 * @param count - How many there's room for
 */
export function choosePictures(
  shown: string[],
  ids: string[],
  count: number,
): string[] {
  const kept = shown.filter((id) => ids.includes(id)).slice(0, count);
  const left = ids.filter((id) => !kept.includes(id));
  const missing = Math.min(count - kept.length, left.length);

  if (missing <= 0) {
    return kept;
  }

  const step = left.length / missing;
  return [
    ...kept,
    ...Array.from({ length: missing }, (_, i) => left[Math.floor(i * step)]),
  ];
}
