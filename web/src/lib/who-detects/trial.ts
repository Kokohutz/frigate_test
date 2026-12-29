/** Let this device look at the picture that everybody gets. */
import axios from "axios";
import type { Detection } from "@/lib/browser-detection/boxes";
import { detectionEngine } from "@/lib/browser-detection/engine";
import type { DetectionDevice } from "@/lib/browser-detection/protocol";
import { lookAt } from "@/lib/browser-detection/still";
import type { GpuTrouble } from "@/lib/gpu/trouble";

export type DeviceTrial = {
  found: Detection[];
  took: number;
  device: DetectionDevice | null;
  /** Why it isn't the GPU, null if it is. */
  gpuTrouble: GpuTrouble | null;
};

/** What's surer than this counts as found. */
const MIN_SCORE = 0.5;
/** The first looks take longer, as a GPU has to prepare for them. */
const WARM_UP = 2;
const LOOKS = 5;

/** Let this device look, which may have to load its model first. */
export async function tryDevice(signal: AbortSignal): Promise<DeviceTrial> {
  const { status } = detectionEngine.getState();

  // whatever has kept it from working may be over
  if (status === "unavailable" || status === "failed") {
    detectionEngine.stop();
  }

  const { data } = await axios.get<Blob>("browser_detection/test_picture", {
    responseType: "blob",
    signal,
  });
  let found: Detection[] = [];
  const times: number[] = [];

  for (let i = 0; i < WARM_UP + LOOKS; i++) {
    const start = performance.now();
    found = await lookAt(data, MIN_SCORE, signal);

    if (i >= WARM_UP) {
      times.push(performance.now() - start);
    }
  }

  const engine = detectionEngine.getState();
  const isRunning = engine.status === "running";
  return {
    found,
    took: times.sort((a, b) => a - b)[Math.floor(times.length / 2)],
    device: isRunning ? engine.device : null,
    gpuTrouble: isRunning ? engine.gpuTrouble : null,
  };
}
