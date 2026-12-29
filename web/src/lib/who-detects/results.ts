/** What came out when somebody looked at the picture that everybody gets. */
import {
  type Box,
  type Detection,
  intersectionOverUnion,
} from "@/lib/browser-detection/boxes";

export type TrialProblem =
  "off" | "blocked" | "money" | "login" | "offline" | "late" | "failed";

/** What the server tells about itself, or about a GPU at Modal. */
export type ServerTrial = {
  state: "waiting" | "starting" | "looking" | "done" | "failed";
  started_at: number;
  found: [label: string, score: number, box: Box][];
  /** Usual milliseconds from asking to the answer. */
  took: number | null;
  /** How many of the server's cores were busy all the time, if that's known. */
  cores: number | null;
  problem: TrialProblem | null;
  message: string;
};

/** Whoever is found has to be where they are, by at least this share. */
const MIN_OVERLAP = 0.4;

/** Which of the people somebody has found. */
export function peopleFound(
  people: readonly Box[],
  found: readonly Pick<Detection, "label" | "box">[],
): boolean[] {
  return people.map((person) =>
    found.some(
      ({ label, box }) =>
        label === "person" && intersectionOverUnion(person, box) >= MIN_OVERLAP,
    ),
  );
}

export const toDetections = ({ found }: ServerTrial): Detection[] =>
  found.map(([label, score, box]) => ({ label, score, box }));

/** A camera with movement asks for about so many looks per second. */
const LOOKS_PER_CAMERA = 5;
/** Beyond this share of the server, other programs would notice. */
const MAX_SHARE = 0.25;

/**
 * How much of the server a single camera with movement would need.
 *
 * @returns The share from 0 to 1, and whether that's too much. Null if it isn't known
 */
export function serverLoad(
  { took, cores }: Pick<ServerTrial, "took" | "cores">,
  allCores: number,
): { share: number; isTooMuch: boolean } | null {
  if (took === null || cores === null) {
    return null;
  }

  const share = Math.min(
    1,
    ((took / 1000) * LOOKS_PER_CAMERA * cores) / allCores,
  );
  return { share, isTooMuch: share > MAX_SHARE };
}
