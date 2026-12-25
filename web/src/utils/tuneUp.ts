import type { Saving, SavingDone, SavingKind } from "@/types/tuneUp";

/** Writes percentages so that small ones can be compared, and told from nothing. */
export function formatShare(percent: number, language: string): string {
  const isTiny = percent > 0 && percent < 0.05;
  const value = isTiny ? 0.1 : Math.round(percent * 10) / 10;
  const digits = value > 0 && value < 10 ? 1 : 0;
  const text = (value / 100).toLocaleString(language, {
    style: "percent",
    minimumFractionDigits: digits,
    maximumFractionDigits: digits,
  });

  return isTiny ? `<${text}` : text;
}

export type SavingGroup = { kind: SavingKind; savings: Saving[] };

/** Puts together what is the same for several cameras, what saves most first. */
export function groupSavings(savings: Saving[]): SavingGroup[] {
  const groups = new Map<SavingKind, Saving[]>();

  savings.forEach((saving) => {
    groups.set(saving.kind, [...(groups.get(saving.kind) ?? []), saving]);
  });

  const sum = (group: SavingGroup) =>
    group.savings.reduce((sum, { saves }) => sum + saves, 0);

  return [...groups]
    .map(([kind, savings]) => ({ kind, savings }))
    .sort((a, b) => sum(b) - sum(a));
}

export type CameraResult = {
  camera: string;
  /** The latest comes first. */
  changes: SavingDone[];
  /** What the camera took before all of them. */
  before: number;
  /** What it takes now, or why there's no telling yet. */
  now: number | "measuring" | "pending";
};

/** Gets what all changes of a camera together have brought. */
export function getResults(changes: SavingDone[]): CameraResult[] {
  const cameras = new Set(changes.map(({ camera }) => camera));

  return [...cameras].map((camera) => {
    const own = changes.filter((change) => change.camera === camera);
    // the numbers of the latest one that is in use are about the older ones as well
    const latest = own.find(({ is_pending }) => !is_pending);

    return {
      camera,
      changes: own,
      before: own[own.length - 1].cost_before,
      now: latest ? (latest.cost_now ?? "measuring") : "pending",
    };
  });
}

const MAX_PARTS = 4;

/** Gets the largest parts of Frigate, and what all others take together. */
export function getLargestParts(
  parts: Record<string, number>,
  /** Less than this isn't worth a line of its own. */
  minCost: number,
): { parts: [string, number][]; others: number } {
  const sorted = Object.entries(parts).sort(([, a], [, b]) => b - a);
  const shown = sorted
    .filter(([, cost]) => cost >= minCost)
    .slice(0, MAX_PARTS);
  const others = sorted
    .slice(shown.length)
    .reduce((sum, [, cost]) => sum + cost, 0);

  return { parts: shown, others };
}
