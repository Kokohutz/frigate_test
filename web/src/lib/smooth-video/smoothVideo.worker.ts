/** Makes a video smooth, away from the page, so that both of them stay that way. */
import { takeTurn } from "@/lib/gpu/turn";
import { MotionFinders, SmoothError } from "./model";
import {
  SmoothFailure,
  SmoothRequest,
  SmoothResponse,
  StartRequest,
} from "./protocol";
import { Smoother } from "./smoother";

const PROGRESS_INTERVAL = 1000;

let smoother: Smoother | null = null;
let pace = 1;

function respond(response: SmoothResponse): void {
  self.postMessage(response);
}

function fail(error: unknown): void {
  smoother = null;
  respond({
    type: "failed",
    failure:
      error instanceof Error && "failure" in error
        ? (error.failure as SmoothFailure)
        : "load",
    message: error instanceof Error ? error.message : String(error),
  });
}

/** The page has another start of time, but knows the same time of day. */
const now = () => performance.timeOrigin + performance.now();

async function start(request: StartRequest): Promise<void> {
  const finders = await takeTurn(() => MotionFinders.load(request));
  finders.gpu.lost.then(({ message }) =>
    fail(new SmoothError("lost", message)),
  );
  smoother = new Smoother(finders, request.canvas, request.maxWidth, {
    onShowing: (isShowing) => respond({ type: "showing", isShowing }),
    onFailure: fail,
  });
  smoother.pace = pace;
  respond({ type: "started" });

  requestAnimationFrame(function draw() {
    if (smoother) {
      requestAnimationFrame(draw);
      smoother.tick(now());
    }
  });
  const reporter = setInterval(() => {
    if (smoother) {
      respond({ type: "progress", ...smoother.progress(now()) });
    } else {
      clearInterval(reporter);
    }
  }, PROGRESS_INTERVAL);
}

self.onmessage = ({ data: request }: MessageEvent<SmoothRequest>) => {
  switch (request.type) {
    case "start":
      start(request).catch(fail);
      break;
    case "frame":
      respond({ type: "taken" });

      if (smoother) {
        smoother.add(request.picture, request.time, request.shownAt);
      } else {
        request.picture.close();
      }
      break;
    case "pace":
      pace = request.pace;

      if (smoother) {
        smoother.pace = pace;
      }
      break;
    case "reset":
      smoother?.reset();
  }
};
