/** The blocks that a camera's settings are built of. */
import type { FrigateConfig } from "@/types/frigateConfig";

/** The blocks for things that a camera looks for. */
export const LOOKS = ["people", "cars", "animals"] as const;
export type Look = (typeof LOOKS)[number];

/** In the order in which they are shown. */
export const BLOCK_GROUPS = [
  { key: "look", kinds: [...LOOKS, "sounds", "faces"] },
  { key: "where", kinds: ["zone", "ignore"] },
  { key: "then", kinds: ["record", "message"] },
] as const;

export type BlockGroup = (typeof BLOCK_GROUPS)[number]["key"];
export type BlockKind = (typeof BLOCK_GROUPS)[number]["kinds"][number];

/** The ones that belong to a place in the picture of a camera. */
export type AreaKind = "zone" | "ignore";

export function isLook(kind: BlockKind): kind is Look {
  return LOOKS.some((look) => look === kind);
}

export function isArea(kind: BlockKind): kind is AreaKind {
  return kind === "zone" || kind === "ignore";
}

export function groupOf(kind: BlockKind): BlockGroup {
  return BLOCK_GROUPS.find(({ kinds }) =>
    (kinds as readonly BlockKind[]).includes(kind),
  )!.key;
}

/** What each of these blocks can look for, the usual ones first. */
const LABELS: Record<Look, { usual: string[]; more: string[] }> = {
  people: { usual: ["person"], more: [] },
  cars: { usual: ["car"], more: ["motorcycle", "bicycle", "bus", "truck"] },
  animals: {
    usual: ["dog", "cat", "fox", "deer", "raccoon"],
    more: [
      "bird",
      "horse",
      "sheep",
      "cow",
      "goat",
      "rabbit",
      "squirrel",
      "skunk",
      "bear",
    ],
  },
};

/** What a block starts with, as far as the model knows it. */
export function usualLabels(look: Look, known: string[]): string[] {
  return LABELS[look].usual.filter((label) => known.includes(label));
}

/** What somebody can choose from. What's chosen already stays there. */
export function labelOptions(
  look: Look,
  known: string[],
  chosen: string[] = [],
): string[] {
  const { usual, more } = LABELS[look];
  return [...usual, ...more].filter(
    (label) => known.includes(label) || chosen.includes(label),
  );
}

export function isLabelOf(look: Look, label: string): boolean {
  const { usual, more } = LABELS[look];
  return usual.includes(label) || more.includes(label);
}

/** Everything that the models can find. */
export function knownLabels(config: FrigateConfig): string[] {
  return [
    ...new Set(
      (config.models ?? []).flatMap(({ labelmap }) =>
        Object.values(labelmap ?? {}).filter(
          (label): label is string => typeof label === "string",
        ),
      ),
    ),
  ];
}

/** Sounds that tell something at home. There are hundreds more. */
export const SOUNDS = [
  "bark",
  "yell",
  "speech",
  "crying",
  "glass",
  "fire_alarm",
  "smoke_detector",
  "siren",
] as const;

/** Several blocks at once. */
export const SETUPS = [
  { key: "door", kinds: ["people", "zone", "message"] },
  { key: "car", kinds: ["cars", "message"] },
  { key: "animals", kinds: ["animals", "message"] },
] as const satisfies readonly { key: string; kinds: readonly BlockKind[] }[];

export type Setup = (typeof SETUPS)[number];
