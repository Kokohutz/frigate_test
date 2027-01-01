import type { CameraConfig, FrigateConfig } from "@/types/frigateConfig";

/** The server recognizes these by their rhythm alone. */
const WITHOUT_MODEL = ["co_alarm"];

/** Somebody has to know about these right away, see frigate/sounds/kinds.py. */
const ALARMS = ["fire_alarm", "co_alarm", "shatter"];

export function isAlarm(sound: string): boolean {
  return ALARMS.includes(sound);
}

/** Whether the server makes an alert of a sound, see get_sound_severity there. */
export function isAlert(
  { review, sounds }: Pick<CameraConfig, "review" | "sounds">,
  sound: string,
): boolean {
  const isKnownAlarm =
    isAlarm(sound) && sounds?.enabled && sounds.listen.includes(sound);
  return (
    review.alerts.enabled &&
    (review.alerts.labels.includes(sound) || Boolean(isKnownAlarm))
  );
}

/** Get the sounds of a camera that somebody else has to recognize for the server. */
function getSounds({ sounds }: CameraConfig): string[] {
  return sounds?.enabled
    ? sounds.listen.filter((sound) => !WITHOUT_MODEL.includes(sound))
    : [];
}

/** Get the names of the cameras with such sounds, and which ones they are. */
export function getListening(
  config: FrigateConfig | undefined,
): Record<string, string[]> {
  return Object.fromEntries(
    Object.values(config?.cameras ?? {})
      .map((camera) => [camera.name, getSounds(camera)] as const)
      .filter(([, sounds]) => sounds.length > 0),
  );
}

/** Whether there's any such sound. */
export function hasSounds(config: FrigateConfig | undefined): boolean {
  return Object.keys(getListening(config)).length > 0;
}
