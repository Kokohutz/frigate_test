import type { CameraConfig } from "@/types/frigateConfig";

/** What a message tells about. */
export type Moment = {
  camera: string;
  /** In seconds since 1970. */
  time: number;
  /** Of what was seen. */
  objectId: string | null;
};

/** For so many seconds, what goes on now matters more than what was. */
const STILL_LIVE = 60;

/** So many seconds before it are shown, too. */
const LEAD = 5;

export function readMoment(params: URLSearchParams): Moment | null {
  const camera = params.get("camera");
  const time = Number(params.get("time"));

  return camera && time > 0
    ? { camera, time, objectId: params.get("id") }
    : null;
}

/**
 * Get the page that shows a moment best.
 *
 * @param settings Of its camera, or nothing if they can't see that one
 */
export function getMomentPage(
  { camera, time, objectId }: Moment,
  settings: Pick<CameraConfig, "record"> | undefined,
  now: number,
): string {
  if (settings && now - time < STILL_LIVE) {
    return `/#${encodeURIComponent(camera)}`;
  }

  // that page also tells when it's about a camera that they can't see
  if (!settings || settings.record.enabled || !objectId) {
    return `/review?${new URLSearchParams({
      timestamp: `${camera}_${Math.floor(time) - LEAD}`,
    })}`;
  }

  return `/explore?${new URLSearchParams({ event_id: objectId })}`;
}
