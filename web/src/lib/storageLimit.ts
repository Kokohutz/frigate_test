import { FrigateConfig } from "@/types/frigateConfig";
import { CameraStorage } from "@/types/stats";

/** Frigate counts in MiB, and a limit of 1 GB is 1024 of them. */
export const MIB_PER_GB = 1024;

/** How much the cameras record in a day, in MiB. */
export function getDailySize(cameras: CameraStorage): number {
  return Object.values(cameras).reduce(
    (sum, camera) => sum + camera.bandwidth * 24,
    0,
  );
}

/** Cameras that don't keep their footage for as many days as all others. */
export function getCamerasWithOwnDays(config: FrigateConfig): string[] {
  return Object.values(config.cameras)
    .filter(
      ({ record }) =>
        record.enabled &&
        record.continuous?.days !== config.record.continuous?.days,
    )
    .map((camera) => camera.friendly_name || camera.name);
}
