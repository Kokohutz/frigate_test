import { useCallback, useMemo } from "react";
import { useSearchParams } from "react-router-dom";
import { Side } from "@/lib/paths/hits";
import { TimeSpan } from "@/lib/paths/search";
import { readShape, Shape, writePlaces } from "@/lib/paths/shape";

/** What's shown on the page for paths. All of it is in the address. */
export type PathsState = {
  camera: string | null;
  /** The chosen days, in seconds since 1970. */
  days: TimeSpan | null;
  /** Only this part of them. */
  part: TimeSpan | null;
  labels: string[];
  /** Only those with these names, or with none if it's empty. */
  names: string[];
  /** Only what was unusual. */
  isOnlyUnusual: boolean;
  shape: Shape | null;
  /** Only those that crossed the line to this side. */
  side: Side | null;
  /** Which one is played, and from when on. */
  played: { id: string; time: number } | null;
};

const NOTHING: PathsState = {
  camera: null,
  days: null,
  part: null,
  labels: [],
  names: [],
  isOnlyUnusual: false,
  shape: null,
  side: null,
  played: null,
};

/** Link to the page with something chosen on it already. */
export function linkToPaths(state: Partial<PathsState>): string {
  return `/paths?${new URLSearchParams(writeState({ ...NOTHING, ...state }))}`;
}

/** Keep the state of the page in its address, so that going back brings it back. */
export function usePathsAddress() {
  const [params, setParams] = useSearchParams();

  const state = useMemo<PathsState>(() => {
    const id = params.get("object");
    const time = Number(params.get("time"));
    const side = params.get("side");

    return {
      camera: params.get("camera"),
      days: readSpan(params.get("days")),
      part: readSpan(params.get("part")),
      labels: params.get("labels")?.split(".").filter(Boolean) ?? [],
      names: readNames(params.get("names")),
      isOnlyUnusual: params.get("unusual") === "1",
      shape: readShape(params.get("line"), params.get("area")),
      side: side === "left" || side === "right" ? side : null,
      played: id && time > 0 ? { id, time } : null,
    };
  }, [params]);

  const update = useCallback(
    (changes: Partial<PathsState>) =>
      setParams(
        writeState({ ...state, ...changes }),
        // it's still the same page
        { replace: true },
      ),
    [state, setParams],
  );

  return [state, update] as const;
}

function writeState({
  camera,
  days,
  part,
  labels,
  names,
  isOnlyUnusual,
  shape,
  side,
  played,
}: PathsState): Record<string, string> {
  return Object.fromEntries(
    Object.entries({
      camera,
      days: writeSpan(days),
      part: writeSpan(part),
      labels: labels.join("."),
      // a name can have any sign in it
      names: names.length ? JSON.stringify(names) : null,
      unusual: isOnlyUnusual ? "1" : null,
      line: shape?.kind === "line" ? writePlaces(shape.places) : null,
      area: shape?.kind === "area" ? writePlaces(shape.places) : null,
      side: shape?.kind === "line" ? side : null,
      object: played?.id,
      time: played?.time.toFixed(1),
    }).filter((entry): entry is [string, string] => Boolean(entry[1])),
  );
}

function readNames(text: string | null): string[] {
  try {
    const names: unknown = JSON.parse(text ?? "[]");
    return Array.isArray(names)
      ? names.filter((name) => typeof name === "string")
      : [];
  } catch {
    return [];
  }
}

function writeSpan(span: TimeSpan | null): string | null {
  return span && `${Math.round(span.after)}-${Math.round(span.before)}`;
}

function readSpan(text: string | null): TimeSpan | null {
  const [after, before] = text?.split("-").map(Number) ?? [];
  return after > 0 && before > after ? { after, before } : null;
}
