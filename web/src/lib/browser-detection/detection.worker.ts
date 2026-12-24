/**
 * Finds objects with the GPU or the CPU of the device that has the page open. It's
 * a worker, so that the page stays smooth meanwhile.
 */
import { Detector, LoadError, Picture } from "./detector";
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

let detector: Detector | null = null;

async function load(request: LoadRequest): Promise<void> {
  try {
    // only what this device needs is downloaded
    if (request.device === "gpu") {
      const { loadGpuDetector } = await import("./gpuDetector");
      detector = await loadGpuDetector(request, (message) =>
        respond({ type: "lost", message }),
      );
    } else {
      const { loadCpuDetector } = await import("./cpuDetector");
      detector = await loadCpuDetector(request);
    }

    respond({ type: "loaded", device: detector.device });
  } catch (error) {
    respond({
      type: "load-failed",
      failure: error instanceof LoadError ? error.failure : "load",
      message: describe(error),
    });
  }
}

async function detect(request: DetectRequest): Promise<void> {
  const { id, minScore, budget } = request;
  let picture: Picture | null = null;

  try {
    picture =
      request.picture instanceof Blob
        ? await createImageBitmap(request.picture)
        : request.picture;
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

self.onmessage = ({ data: request }: MessageEvent<WorkerRequest>) => {
  queue = queue.then(() =>
    request.type === "load" ? load(request) : detect(request),
  );
};
