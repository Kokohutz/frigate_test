/**
 * Finds objects with the GPU or the CPU of the device that has the page open. It's
 * a worker, so that the page stays smooth meanwhile.
 */
import { takeTurn } from "@/lib/gpu/turn";
import { Box } from "./boxes";
import { Detector, LoadError, Picture, pictureSize } from "./detector";
import {
  DetectRequest,
  LoadRequest,
  WorkerRequest,
  WorkerResponse,
} from "./protocol";

function respond(response: WorkerResponse): void {
  self.postMessage(response);
}

function describe(error: unknown): string {
  return error instanceof Error ? error.message : String(error);
}

/** There may be a second copy of its class (see below), so that doesn't tell. */
function isLoadError(error: unknown): error is LoadError {
  return error instanceof Error && "failure" in error;
}

let detector: Detector | null = null;

async function load(request: LoadRequest): Promise<void> {
  try {
    // only what this device needs is downloaded
    if (request.device === "gpu") {
      const { loadGpuDetector } = await import("./gpuDetector");
      detector = await takeTurn(() =>
        loadGpuDetector(request, (message) =>
          respond({ type: "lost", message }),
        ),
      );
    } else {
      const { loadCpuDetector } = await import("./cpuDetector");
      detector = await loadCpuDetector(request);
    }

    respond({ type: "loaded", device: detector.device });
  } catch (error) {
    respond({
      type: "load-failed",
      failure: isLoadError(error) ? error.failure : "load",
      message: describe(error),
    });
  }
}

async function open(
  picture: DetectRequest["picture"],
  area: Box | undefined,
): Promise<Picture> {
  if (picture instanceof Blob) {
    return createImageBitmap(picture);
  }

  if (!area) {
    return picture;
  }

  const { width, height } = pictureSize(picture);
  const [left, top, right, bottom] = area;

  try {
    return await createImageBitmap(
      picture,
      left * width,
      top * height,
      (right - left) * width,
      (bottom - top) * height,
    );
  } finally {
    picture.close();
  }
}

async function detect(request: DetectRequest): Promise<void> {
  const { id, minScore, budget } = request;
  let picture: Picture | null = null;

  try {
    picture = await open(request.picture, request.area);
    const start = performance.now();
    const detections = await detector!.detect(picture, minScore, budget);
    const runTime = performance.now() - start;
    respond({ type: "detected", id, detections, runTime });
  } catch (error) {
    respond({ type: "detect-failed", id, message: describe(error) });
  } finally {
    picture?.close();
  }
}

// one after the other, since the runtimes can only do one run at a time
let queue: Promise<void> = Promise.resolve();

// The detectors share code with this file, so they may import it once it's built. Safari
// then runs all of it again, and only the first time has the detector
self.onmessage ??= ({ data: request }: MessageEvent<WorkerRequest>) => {
  queue = queue.then(() =>
    request.type === "load" ? load(request) : detect(request),
  );
};
