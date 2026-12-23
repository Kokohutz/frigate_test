import type { CameraStats } from "@/types/stats";

// full size images per second below which there is nothing worth comparing
const MIN_WORK = 0.05;

/**
 * Share of the detection work that the CPU saver avoided lately, in percent.
 *
 * "idle" when nothing happened that needs detection, undefined when there are
 * no measurements: the CPU saver is off or was only just turned on.
 */
export function getWorkSaved(
  cameras: (CameraStats | undefined)[],
): number | "idle" | undefined {
  const measured = cameras.filter((camera) => camera?.detection_work != null);

  if (measured.length === 0) {
    return undefined;
  }

  let done = 0;
  let saved = 0;

  measured.forEach((camera) => {
    done += camera?.detection_work ?? 0;
    saved += camera?.detection_work_saved ?? 0;
  });

  return done + saved < MIN_WORK
    ? "idle"
    : Math.round((saved / (done + saved)) * 100);
}
