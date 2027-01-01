import type { Detection } from "./boxes";
import { detectionEngine } from "./engine";

/** This device can't detect anything. */
export class CantDetect extends Error {}

/**
 * Let this device look at a single picture, as soon as it has time.
 *
 * The first time, it has to load the model, which can take a while.
 */
export function lookAt(
  picture: Blob,
  minScore: number,
  signal: AbortSignal,
): Promise<Detection[]> {
  return new Promise((resolve, reject) => {
    let isTaken = false;

    const leave = () => {
      remove();
      unsubscribe();
      signal.removeEventListener("abort", abort);
    };
    const abort = () => {
      leave();
      reject(signal.reason);
    };
    const giveUp = () => {
      leave();
      reject(new CantDetect());
    };
    const checkEngine = () => {
      const { status } = detectionEngine.getState();

      if (status === "unavailable" || status === "failed") {
        giveUp();
      }
    };

    const remove = detectionEngine.add({
      kind: "live",
      interval: 0,
      minScore,
      take: async () => {
        if (isTaken) {
          return null;
        }

        isTaken = true;
        return picture;
      },
      receive: ({ detections }) => {
        leave();
        resolve(detections);
      },
      miss: giveUp,
    });
    const unsubscribe = detectionEngine.subscribe(checkEngine);
    signal.addEventListener("abort", abort);

    if (signal.aborted) {
      abort();
    } else {
      checkEngine();
      detectionEngine.wake();
    }
  });
}
