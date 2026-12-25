/** What moves can have three colors that everybody can tell apart, and gray. */
export type Kind = "people" | "vehicles" | "animals" | "others";

export const KINDS: Kind[] = ["people", "vehicles", "animals", "others"];

const LABELS: Partial<Record<Kind, string[]>> = {
  people: ["person", "face", "baby", "baby_stroller"],
  vehicles: [
    ...["car", "vehicle", "truck", "van", "bus", "school_bus", "garbage_truck"],
    ...["motorcycle", "bicycle", "rickshaw", "train", "boat", "airplane"],
    "license_plate",
  ],
  animals: [
    ...["animal", "bird", "cat", "dog", "horse", "sheep", "cow", "goat"],
    ...["elephant", "bear", "zebra", "giraffe", "kangaroo", "deer", "fox"],
    ...["squirrel", "rabbit", "raccoon", "skunk", "possum", "rodent"],
  ],
};

const kindByLabel = new Map(
  KINDS.flatMap((kind) => (LABELS[kind] ?? []).map((label) => [label, kind])),
);

export function kindOf(label: string): Kind {
  return kindByLabel.get(label) ?? "others";
}
