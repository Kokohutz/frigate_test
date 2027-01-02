/** Decodes short pieces of recordings with the browser's own video decoder. */
import type { Box } from "./boxes";
import { waitFor } from "./waitFor";

/** So many pictures may wait for the decoder. Each one takes a lot of memory. */
const MAX_QUEUE = 8;
/** Not every browser tells when there's room again. */
const ASK_AGAIN = 100;

/** Cut a part out of a picture, which is closed afterwards. */
async function cutOut(
  frame: VideoFrame,
  [left, top, right, bottom]: Box,
): Promise<ImageBitmap | null> {
  const { displayWidth: width, displayHeight: height } = frame;
  const x = Math.round(left * width);
  const y = Math.round(top * height);

  try {
    return await createImageBitmap(
      frame,
      x,
      y,
      Math.max(1, Math.round(right * width) - x),
      Math.max(1, Math.round(bottom * height) - y),
    );
  } catch {
    return null;
  } finally {
    frame.close();
  }
}

/**
 * Decode pictures that follow each other, and cut a part out of some of them.
 *
 * @param pictures The first one is a whole one, and the others only tell what changes
 * @param areas Which ones are wanted, by their number, and which part of them
 * @returns The number and the part of each of those, which the caller has to close.
 *   There are fewer if the video is damaged
 */
export async function* cutOutOf(
  config: VideoDecoderConfig,
  pictures: Uint8Array[],
  areas: ReadonlyMap<number, Box>,
  signal: AbortSignal,
): AsyncGenerator<[number: number, part: ImageBitmap]> {
  const parts: [number, Promise<ImageBitmap | null>][] = [];
  const decoder = new VideoDecoder({
    output: (frame) => {
      const area = areas.get(frame.timestamp);

      if (area) {
        parts.push([frame.timestamp, cutOut(frame, area)]);
      } else {
        frame.close();
      }
    },
    // it's closed by then, which is noticed below
    error: () => undefined,
  });

  async function* takeParts(): AsyncGenerator<[number, ImageBitmap]> {
    for (let next = parts.shift(); next; next = parts.shift()) {
      const [number, cutting] = next;
      const part = await cutting;

      if (part) {
        yield [number, part];
      }
    }
  }

  try {
    decoder.configure(config);

    for (const [timestamp, data] of pictures.entries()) {
      while (decoder.decodeQueueSize >= MAX_QUEUE) {
        await waitForRoom(decoder, signal);
      }

      signal.throwIfAborted();

      if (decoder.state !== "configured") {
        break;
      }

      decoder.decode(
        new EncodedVideoChunk({
          type: timestamp === 0 ? "key" : "delta",
          timestamp,
          data,
        }),
      );
      yield* takeParts();
    }

    if (decoder.state === "configured") {
      await decoder.flush().catch(() => undefined);
    }

    signal.throwIfAborted();
    yield* takeParts();
  } finally {
    if (decoder.state !== "closed") {
      decoder.close();
    }

    for (const [, cutting] of parts) {
      void cutting.then((part) => part?.close());
    }
  }
}

function waitForRoom(
  decoder: VideoDecoder,
  signal: AbortSignal,
): Promise<void> {
  return waitFor(signal, (resolve) => {
    const timer = window.setTimeout(resolve, ASK_AGAIN);
    const stop = () => {
      window.clearTimeout(timer);
      decoder.removeEventListener("dequeue", go);
    };
    const go = () => {
      stop();
      resolve();
    };
    decoder.addEventListener("dequeue", go);
    return stop;
  });
}
