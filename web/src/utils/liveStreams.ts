import type { CameraConfig } from "@/types/frigateConfig";

/** Where go2rtc hands on the streams of cameras. */
const RESTREAM = /^rtsp:\/\/(?:127\.0\.0\.1|localhost):8554\/([^?#]+)/;

/**
 * The stream for a camera that is shown together with others.
 *
 * The large one of every camera at once would be too much for many devices and
 * connections, and nobody could see the difference in such a small picture.
 */
export function tileStreamOf(
  { live, ffmpeg }: Pick<CameraConfig, "live" | "ffmpeg">,
  /** How many cameras there are on the page. */
  count: number,
): string {
  const streams = Object.values(live.streams ?? {});
  const detectInput = ffmpeg?.inputs?.find(({ roles }) =>
    roles.includes("detect"),
  );
  const small = detectInput && RESTREAM.exec(detectInput.path)?.[1];

  return (
    (count > 1 && streams.find((stream) => stream === small)) ||
    streams[0] ||
    ""
  );
}
