import type { CameraConfig } from "@/types/frigateConfig";

/**
 * How many milliseconds later something is in the recordings than live detection
 * says: as it was set by hand, or else as the server has measured it.
 */
export function shiftOfRecordings(camera?: CameraConfig): number {
  return camera?.measured_shift?.is_used
    ? camera.measured_shift.offset
    : (camera?.detect?.annotation_offset ?? 0);
}

/** The shift as the server has measured it, or none as long as it isn't known. */
export function measuredShift(camera?: CameraConfig): number {
  return camera?.measured_shift?.offset ?? 0;
}

/** What to save for a shift. Without a value, it's the measured one from then on. */
export function shiftToSave(shift: number, camera?: CameraConfig): number | "" {
  return shift === measuredShift(camera) ? "" : shift;
}
