import type { CameraConfig, FrigateConfig } from "@/types/frigateConfig";

/** Whatever can be recognized, by where it's usually heard. */
export const SOUND_GROUPS = {
  danger: ["fire_alarm", "co_alarm", "shatter", "gunshot"],
  outside: ["siren", "car_alarm", "honk"],
  home: ["crying", "bark", "meow", "doorbell", "knock", "yell", "speech"],
} as const;

export const ALL_SOUNDS: readonly string[] = Object.values(SOUND_GROUPS).flat();

/** Fewer than half of these are recognized, see docs/docs/usage/sounds.md. */
const OFTEN_MISSED = ["knock", "yell"];

export function isOftenMissed(sound: string): boolean {
  return OFTEN_MISSED.includes(sound);
}

/** The server recognizes these by their rhythm alone. */
const WITHOUT_MODEL = ["co_alarm"];

/** Somebody has to know about these right away, see frigate/sounds/kinds.py. */
const ALARMS = ["fire_alarm", "co_alarm", "shatter"];

export function isAlarm(sound: string): boolean {
  return ALARMS.includes(sound);
}

/** What can be heard, for a camera or for all of them. */
type Hearing = {
  audio?: { enabled_in_config: boolean | null; listen: string[] };
  sounds?: CameraConfig["sounds"];
};

/** Whether a sound is an alert even if nobody has chosen it as one. */
export function isAlwaysAlert({ sounds }: Hearing, sound: string): boolean {
  return Boolean(
    isAlarm(sound) && sounds?.enabled && sounds.listen.includes(sound),
  );
}

/** Whether the server makes an alert of a sound, see get_sound_severity there. */
export function isAlert(
  camera: Pick<CameraConfig, "review" | "sounds">,
  sound: string,
): boolean {
  const { enabled, labels } = camera.review.alerts;
  return enabled && (labels.includes(sound) || isAlwaysAlert(camera, sound));
}

/** What may be heard at a camera, no matter who listens: the server itself or others. */
export function getSoundLabels({ sounds, audio }: Hearing): string[] {
  return [
    ...new Set([
      ...(sounds?.enabled ? sounds.listen : []),
      ...(audio?.enabled_in_config ? audio.listen : []),
    ]),
  ];
}

/** Get the labels of sounds, also of those that nobody listens for any more. */
export function getAllSoundLabels(
  config: FrigateConfig | undefined,
): Set<string> {
  const cameras = Object.values(config?.cameras ?? {});
  // some models find things that have the name of a sound
  const objects = new Set(cameras.flatMap(({ objects }) => objects.track));
  const labels = [...ALL_SOUNDS, ...cameras.flatMap(getSoundLabels)];
  return new Set(labels.filter((label) => !objects.has(label)));
}

/** Whether a label is something to hear, as some of them are objects as well. */
export function isSound({ sounds, audio }: Hearing, label: string): boolean {
  return Boolean(
    sounds?.listen.includes(label) || audio?.listen.includes(label),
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
