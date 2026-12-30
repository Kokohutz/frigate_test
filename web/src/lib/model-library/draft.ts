/** What somebody wants a model to do, until it's saved. */
import type {
  LibraryModel,
  LibraryModelConfig,
  LibraryThing,
} from "@/types/modelLibrary";

export type Draft = {
  /** What to look for, by the number that the model has for it. */
  labels: Record<number, string>;
  /** Empty for all of them. */
  cameras: string[];
  minScore: number;
  alerts: boolean;
};

const MAX_LABEL_LENGTH = 20;
/** Models that know more than this are rarely wanted for all of it. */
const MAX_PRESELECTED = 8;
export const DEFAULT_MIN_SCORE = 0.5;

/** The same as `to_label` in frigate/model_library/kinds.py. */
export function toLabel(name: string): string {
  return name
    .trim()
    .toLowerCase()
    .replace(/[^\p{L}\p{N}_-]+/gu, "_")
    .replace(/_+/g, "_")
    .replace(/^[_-]+/, "")
    .slice(0, MAX_LABEL_LENGTH)
    .replace(/[_-]+$/, "");
}

/**
 * What a model finds that isn't found without it.
 *
 * @param known The labels of the usual model
 */
export function newThings(
  model: LibraryModel,
  known: ReadonlySet<string>,
): LibraryThing[] {
  return model.finds.filter(({ label }) => label && !known.has(label));
}

export function startDraft(
  model: LibraryModel,
  known: ReadonlySet<string>,
  config?: LibraryModelConfig,
): Draft {
  if (config) {
    return {
      labels: Object.fromEntries(
        config.things.map(({ number, label }) => [number, label]),
      ),
      cameras: config.cameras,
      minScore: config.min_score,
      alerts: config.alerts,
    };
  }

  const things = model.is_named ? newThings(model, known) : [];
  const chosen = things.length <= MAX_PRESELECTED ? things : [];
  return {
    labels: Object.fromEntries(
      chosen.map(({ number, label }) => [number, label]),
    ),
    cameras: [],
    minScore: DEFAULT_MIN_SCORE,
    alerts: true,
  };
}

/** What to write to the config. */
export function toConfig({
  labels,
  cameras,
  minScore,
  alerts,
}: Draft): LibraryModelConfig {
  return {
    enabled: true,
    things: Object.entries(labels)
      .filter(([, label]) => label)
      .map(([number, label]) => ({ number: Number(number), label })),
    cameras,
    min_score: minScore,
    alerts,
  };
}

/** Megabytes, without decimals unless it's tiny. */
export function toMegabytes(bytes: number, language: string): string {
  const megabytes = bytes / 1024 / 1024;
  return megabytes.toLocaleString(language, {
    maximumFractionDigits: megabytes < 10 ? 1 : 0,
  });
}
