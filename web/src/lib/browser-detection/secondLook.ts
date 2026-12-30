/**
 * Goes over recordings again when this device has time to spare, to find what the
 * live detection has missed.
 *
 * The server hands out pictures just as they were recorded, so this device decodes
 * them as well. The other end is frigate/second_look/.
 */
import { Box, combineScales, Detection } from "./boxes";
import { MAX_OVERLAP } from "./decode";
import type { Findings } from "./frameLooker";
import { KeyframeDecoder } from "./keyframes";
import { PAGE_ID } from "./serverLink";
import { Ability, ServerWork } from "./serverWork";

/** Why the server has nothing to look at for this device. */
export type IdleReason =
  | "off"
  | "done"
  /** The results of this device are of no use. */
  | "unfit"
  /** This browser can't decode what's left. */
  | "codec"
  /** What's left takes a device with a GPU. */
  | "gpu"
  /** The recordings can't be read. */
  | "missing";

/** What there is to show about the picture that was looked at last. */
export type SeenPicture = {
  camera: string;
  /** Unix timestamp */
  time: number;
  /** Closed after the call. */
  frame: VideoFrame;
  detections: Detection[];
};

type PackedPicture = { time: number; looks: Box[]; data: Uint8Array };

/** Pictures from some recordings that follow each other. */
type Package = {
  id: string;
  camera: string;
  minScore: number;
  recordings: number;
  video: VideoDecoderConfig;
  pictures: PackedPicture[];
};

type Header = {
  id: string;
  camera: string;
  min_score: number;
  recordings: number;
  codec: string;
  /** What the decoder has to know, as base64. */
  description: string;
  pictures: { time: number; size: number; looks: Box[] }[];
};

/** The label, the score and the four sides of the box. */
type ShortDetection = [string, number, ...Box];

function unpack(message: ArrayBuffer): Package {
  const length = new DataView(message).getUint32(0, true);
  const { id, camera, min_score, recordings, codec, description, pictures } =
    JSON.parse(
      new TextDecoder().decode(new Uint8Array(message, 4, length)),
    ) as Header;
  let start = 4 + length;

  return {
    id,
    camera,
    minScore: min_score,
    recordings,
    video: {
      codec,
      description: Uint8Array.from(atob(description), (char) =>
        char.charCodeAt(0),
      ),
      optimizeForLatency: true,
    },
    pictures: pictures.map(({ time, size, looks }) => {
      const data = new Uint8Array(message, start, size);
      start += size;
      return { time, looks, data };
    }),
  };
}

class SecondLook extends ServerWork<IdleReason> {
  private readonly viewers = new Set<(seen: SeenPicture) => void>();

  /** Get to see every picture that was looked at. */
  watch(viewer: (seen: SeenPicture) => void): () => void {
    this.viewers.add(viewer);
    return () => this.viewers.delete(viewer);
  }

  protected askForWork({ kind, codecs }: Ability) {
    return { url: "second_look/next", body: { page: PAGE_ID, kind, codecs } };
  }

  /** Returns how many recordings it was. */
  protected async handle(
    message: ArrayBuffer,
    signal: AbortSignal,
  ): Promise<number> {
    const next = unpack(message);
    const pictures = await this.lookAt(next, signal);
    await this.answer(
      `second_look/${next.id}/results`,
      { page: PAGE_ID, pictures },
      signal,
    );
    return next.recordings;
  }

  private async lookAt(
    { camera, minScore, video, pictures }: Package,
    signal: AbortSignal,
  ): Promise<(ShortDetection[][] | null)[]> {
    const decoder = new KeyframeDecoder(video);
    const results: (ShortDetection[][] | null)[] = [];

    try {
      for (const { time, looks, data } of pictures) {
        await this.letPass(signal);
        const frame = await decoder.decode(data);
        signal.throwIfAborted();

        if (!frame) {
          results.push(null);
          continue;
        }

        try {
          const findings = await this.looker.lookAt(
            frame,
            looks,
            minScore,
            signal,
          );
          results.push(
            findings &&
              findings.map((found) =>
                found.map(({ label, score, box }) => [label, score, ...box]),
              ),
          );

          if (findings) {
            this.show(camera, time, frame, findings);
          }
        } finally {
          frame.close();
        }
      }
    } finally {
      decoder.close();
    }

    return results;
  }

  private show(
    camera: string,
    time: number,
    frame: VideoFrame,
    [whole, ...closer]: Findings,
  ): void {
    if (this.viewers.size === 0) {
      return;
    }

    // from close up, somebody may only be seen in part
    const detections = combineScales(closer.flat(), whole, MAX_OVERLAP);
    this.viewers.forEach((viewer) =>
      viewer({ camera, time, frame, detections }),
    );
  }
}

export const secondLook = new SecondLook();
