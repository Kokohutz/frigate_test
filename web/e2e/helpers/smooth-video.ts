/**
 * Smooth motion on machines without a GPU. A stand-in for the worker that calculates the
 * pictures in between paints something that isn't in any video.
 */
import type { Page } from "@playwright/test";

const MODEL = {
  id: "motion",
  file: "motion.onnx",
  half_file: "h.onnx",
  sizes: [],
};

/** Paints everything green, with brighter lines. */
export const PAINTER = `
  context.fillStyle = "rgb(0, 130, 0)";
  context.fillRect(0, 0, width, height);
  context.fillStyle = "rgb(120, 220, 120)";
  for (let x = 20; x < width; x += 40) context.fillRect(x, 0, 2, height);
  for (let y = 20; y < height; y += 40) context.fillRect(0, y, width, 2);
`;

/** @param painter What it does with a context, a width and a height */
export const smoothWorker = (painter = PAINTER) => `
  let context, isShowing = false;
  self.onmessage = ({ data }) => {
    if (data.type === "start") {
      context = data.canvas.getContext("2d");
      self.postMessage({ type: "started" });
    } else if (data.type === "frame") {
      self.postMessage({ type: "taken" });
      const { canvas } = context;
      const width = canvas.width = data.picture.displayWidth;
      const height = canvas.height = data.picture.displayHeight;
      data.picture.close();
      ${painter}
      if (!isShowing) {
        isShowing = true;
        self.postMessage({ type: "showing", isShowing });
      }
      self.postMessage({
        type: "progress", ownRate: 10, rate: 60, lookTime: 12, delay: 0, isMoving: true,
      });
    } else if (data.type === "reset") {
      isShowing = false;
      self.postMessage({ type: "showing", isShowing });
    }
  };
`;

export async function installSmoothVideo(
  page: Page,
  worker = smoothWorker(),
): Promise<void> {
  await page.route("**/api/smooth_video/model", (route) =>
    route.fulfill({ json: MODEL }),
  );
  await page.route("**/assets/smoothVideo.worker*.js", (route) =>
    route.fulfill({ contentType: "text/javascript", body: worker }),
  );
}
