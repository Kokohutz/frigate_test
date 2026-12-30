import { RESTREAM_PREFIX } from "@/components/config-form/theme/fields/streamSource";
import type { StreamConfig } from "@/types/cameraWizard";
import type { CameraConfig } from "@/types/frigateConfig";

/** What go2rtc can fetch just as well as ffmpeg. */
const SHAREABLE = /^(rtsps?|rtmp):\/\//i;

/** Whether go2rtc could fetch a video for everybody who needs it. */
export function isShareable(url: string): boolean {
  return SHAREABLE.test(url) && !url.startsWith(RESTREAM_PREFIX);
}

/**
 * Write a login the way go2rtc needs it. The one of ffmpeg is written with any characters,
 * up to the last @, and Frigate escapes it itself. Variables stay as they are.
 */
export function escapeLogin(url: string): string {
  return url.replace(
    /^(\w+:\/\/)([^:@/]*):(.*)@/,
    (_, scheme: string, user: string, password: string) =>
      `${scheme}${escapePart(user)}:${escapePart(password)}@`,
  );
}

const escapePart = (text: string) =>
  encodeURIComponent(text).replace(/%7B/g, "{").replace(/%7D/g, "}");

/** Whether a new camera uses go2rtc for this, which it does unless somebody says no. */
export function isShared(stream: StreamConfig): boolean {
  return stream.restream ?? isShareable(stream.url);
}

/** Whether recording and detecting have connections to the camera of their own. */
export function hasOwnConnections(camera: CameraConfig): boolean {
  return camera.ffmpeg.inputs.some(({ path }) => isShareable(path));
}
