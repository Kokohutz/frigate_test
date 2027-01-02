/** What can be told about the looks of vehicles and animals. */
import { kindOf } from "@/lib/paths/kinds";
import { hasPlate } from "@/lib/plates";

/** The same as in frigate/pictures/kinds.py. Each look is only in one of the lists. */
export const LOOKS = {
  vehicle_color: [
    ...["black", "white", "gray", "red", "blue", "green"],
    ...["yellow", "orange", "brown", "purple", "pink"],
  ],
  vehicle_type: ["car", "pickup", "van", "bus", "truck"],
  animal: [
    ...["dog", "cat", "fox", "coyote", "bear", "bobcat", "deer", "boar"],
    ...["raccoon", "skunk", "opossum", "groundhog", "squirrel", "chipmunk"],
    ...["rabbit", "rat", "hedgehog", "bird", "duck", "chicken", "turkey"],
    ...["horse", "cow", "sheep", "goat"],
  ],
} as const satisfies Record<string, readonly string[]>;

export type LookGroup = keyof typeof LOOKS;

/** What's certain enough about something. */
export type Looks = Partial<Record<LookGroup, string>>;

export const LOOK_GROUPS = Object.keys(LOOKS) as LookGroup[];

/** Get what can be told about objects with these labels. */
export function looksOf(labels: readonly string[]): LookGroup[] {
  const areVehicles = labels.some(hasPlate);
  const areAnimals = labels.some((label) => kindOf(label) === "animals");
  return LOOK_GROUPS.filter((group) =>
    group === "animal" ? areAnimals : areVehicles,
  );
}

/** Keep only those of some groups. */
export function keepLooks(
  looks: readonly string[],
  groups: readonly LookGroup[],
): string[] {
  return looks.filter((look) =>
    groups.some((group) => (LOOKS[group] as readonly string[]).includes(look)),
  );
}
