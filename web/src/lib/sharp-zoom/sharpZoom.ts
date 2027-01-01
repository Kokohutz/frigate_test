/**
 * Draws a picture sharper than browsers do while it's shown larger than it is.
 *
 * The drawing lies on the picture and only covers what's in view. The player goes on
 * below it, so the picture of the camera is there whatever happens here.
 */
import type { ReactZoomPanPinchContext } from "react-zoom-pan-pinch";
import type { Box } from "@/lib/browser-detection/boxes";
import {
  DRAWN_EVENT,
  PictureElement,
  resolutionOf,
  watchPictures,
} from "@/lib/browser-detection/pictures";
import { measureSheet, Sheet } from "@/lib/browser-detection/scene";
import {
  getSmoothPicture,
  subscribeSmoothState,
} from "@/lib/smooth-video/smoothVideo";
import type { Enlarger, Part, Size } from "./enlarger";
import { Pace } from "./pace";
import { sharpWatch } from "./preference";

/** How many pixels of the screen a pixel of the picture has to cover. */
const MIN_ENLARGED = 1.3;
/** Nobody sees more than that. */
const MAX_DRAWN_PIXELS = 2560 * 1440;

/** Nobody wants to wait longer for a picture, in milliseconds. */
const MAX_INTERVAL = 250;

/** Somebody may zoom in again soon, in milliseconds. */
const KEEP_TIME = 10_000;

/** Browsers take the GPU away from pages now and then, but not all the time. */
const MAX_LOSSES = 3;

/**
 * For tests on machines without a GPU, which the browser then simulates. Says how many
 * times faster a real one would be.
 */
const SOFTWARE_GPU_KEY = "sharp-zoom-software-gpu";
const softwareGpu = Number(localStorage.getItem(SOFTWARE_GPU_KEY));

/** What this device can do, whatever the picture. */
const pace = new Pace();
let isPossible = true;
let losses = 0;

/** Those that are on screen right now. The auto view has several. */
const shown = new Set<SharpZoom>();
const listeners = new Set<() => void>();

/** Whether something is drawn sharper right now. */
export const getIsSharpening = (): boolean => shown.size > 0;

export function subscribeSharpening(listener: () => void): () => void {
  listeners.add(listener);
  return () => listeners.delete(listener);
}

function setIsShown(zoom: SharpZoom, isShown: boolean): void {
  const wasSharpening = getIsSharpening();

  if (isShown) {
    shown.add(zoom);
  } else {
    shown.delete(zoom);
  }

  if (getIsSharpening() !== wasSharpening) {
    listeners.forEach((listener) => listener());
  }
}

export class SharpZoom {
  private canvas: HTMLCanvasElement | null = null;
  private enlarger: Enlarger | null = null;
  private isStarting = false;
  private isClosed = false;
  private keepTimer: number | undefined;
  private readonly cleanUps: (() => void)[] = [];

  /** There's a picture that isn't on the GPU yet. */
  private isNew = true;
  private isLoaded = false;
  private lastTime = 0;
  /** Between two pictures, in milliseconds. */
  private interval = MAX_INTERVAL;

  /** The GPU still works on the last drawing. */
  private isBusy = false;
  private isDue = false;

  /**
   * @param holder Lies on the picture, and moves with it
   * @param zoom What moves and magnifies both, null if nothing does
   */
  constructor(
    private readonly picture: PictureElement,
    private readonly holder: HTMLElement,
    private readonly zoom: ReactZoomPanPinchContext | null,
  ) {
    const observer = new ResizeObserver(this.draw);
    observer.observe(holder);
    this.cleanUps.push(() => observer.disconnect());

    if (zoom) {
      this.cleanUps.push(zoom.onChange(this.draw));
    }

    if (picture instanceof HTMLVideoElement) {
      this.followVideo(picture);
    } else {
      this.listen(picture, DRAWN_EVENT, () => {
        this.onPicture();
        // it may be empty as soon as its player returns
        this.isNew = false;
      });
    }
  }

  close(): void {
    this.isClosed = true;
    this.cleanUps.forEach((cleanUp) => cleanUp());
    this.stop();
  }

  private listen(target: EventTarget, event: string, onEvent: () => void) {
    target.addEventListener(event, onEvent);
    this.cleanUps.push(() => target.removeEventListener(event, onEvent));
  }

  private followVideo(video: HTMLVideoElement): void {
    this.cleanUps.push(watchPictures(video, this.onPicture));
    // a picture may be on screen before it can be read, and there's no other one while
    // the video is stopped
    this.listen(video, "loadeddata", this.draw);
    this.listen(video, "seeked", this.draw);
    this.listen(video, "emptied", () => {
      this.isNew = false;
      this.isLoaded = false;
      this.rest();
    });

    // while it's made smooth, something else is on screen
    let handle: number | undefined;
    const followSmooth = () => {
      cancelAnimationFrame(handle!);

      if (getSmoothPicture(video)) {
        handle = requestAnimationFrame(followSmooth);
      }

      this.onPicture();
    };
    this.cleanUps.push(subscribeSmoothState(followSmooth), () =>
      cancelAnimationFrame(handle!),
    );
    followSmooth();
  }

  private readonly onPicture = () => {
    const now = performance.now();
    const elapsed = Math.min(MAX_INTERVAL, now - this.lastTime);
    this.interval += (elapsed - this.interval) * 0.2;
    this.lastTime = now;
    this.isNew = true;
    this.draw();
  };

  private readonly draw = (): void => {
    if (this.isClosed || !isPossible) {
      return;
    }

    const { picture } = this;
    const source = this.smoothPicture ?? picture;
    const size = resolutionOf(source);
    const sheet = measureSheet(this.zoom, picture, this.holder);

    if (!sheet || sheet.width < partOf(size, sheet.box).width * MIN_ENLARGED) {
      this.rest();
      return;
    }

    window.clearTimeout(this.keepTimer);
    this.keepTimer = undefined;
    const { enlarger } = this;

    if (!enlarger) {
      void this.start();
      return;
    }

    if (this.isBusy) {
      this.isDue = true;
      return;
    }

    if (this.isNew && isReadable(source) && enlarger.fits(size)) {
      enlarger.load(source, size);
      this.isNew = false;
      this.isLoaded = true;
    }

    if (this.isLoaded) {
      this.show(enlarger, sheet);
    }
  };

  /** What's on screen instead of a video that is made smooth. */
  private get smoothPicture(): HTMLCanvasElement | null {
    const { picture } = this;
    return picture instanceof HTMLVideoElement
      ? getSmoothPicture(picture)
      : null;
  }

  private show(enlarger: Enlarger, { box, width, height, style }: Sheet): void {
    const { picture } = this;
    const canvas = this.canvas!;
    const part = partOf(enlarger.size, box);
    const work = {
      pixels: part.width * part.height,
      drawnPixels: width * height,
    };
    const isStill = picture instanceof HTMLVideoElement && picture.paused;
    const load = {
      interval: isStill ? MAX_INTERVAL : this.interval,
      isSmooth: this.smoothPicture !== null,
      count: shown.has(this) ? shown.size : shown.size + 1,
    };
    const way = pace.choose(work, load, performance.now());

    if (!way) {
      this.rest();
      return;
    }

    const detail = Math.min(1, Math.sqrt(MAX_DRAWN_PIXELS / work.drawnPixels));
    setSize(canvas, Math.round(width * detail), Math.round(height * detail));
    enlarger.draw(part, way === "smart");
    Object.assign(canvas.style, {
      ...style,
      width: `${width}px`,
      height: `${height}px`,
      visibility: "visible",
    });
    setIsShown(this, true);

    this.isBusy = true;
    void enlarger.finish().then((time) => {
      if (this.enlarger !== enlarger) {
        return;
      }

      pace.note(way, work, time / (softwareGpu || 1));
      this.isBusy = false;

      if (this.isDue) {
        this.isDue = false;
        this.draw();
      }
    });
  }

  private async start(): Promise<void> {
    if (this.isStarting) {
      return;
    }

    this.isStarting = true;

    try {
      const [{ Enlarger }, { NETWORK }] = await Promise.all([
        import("./enlarger"),
        import("./network"),
      ]);
      const canvas = document.createElement("canvas");
      canvas.className = "absolute max-w-none origin-top-left";
      canvas.dataset.testid = "sharp-zoom";
      canvas.style.visibility = "hidden";
      const enlarger = await Enlarger.open(canvas, NETWORK, softwareGpu > 0);

      if (this.isClosed) {
        enlarger.close();
        return;
      }

      canvas.addEventListener("webglcontextlost", () => {
        if (this.enlarger === enlarger) {
          // it takes a new one with the next picture
          this.stop();
          isPossible = ++losses < MAX_LOSSES;
        }
      });
      this.holder.append(canvas);
      this.canvas = canvas;
      this.enlarger = enlarger;
      sharpWatch.start(this);
    } catch {
      // there's no GPU, or it can't do this
      isPossible = false;
    } finally {
      this.isStarting = false;
    }

    this.draw();
  }

  /** There's nothing to do right now. */
  private rest(): void {
    if (this.canvas) {
      this.canvas.style.visibility = "hidden";
      setIsShown(this, false);
      this.keepTimer ??= window.setTimeout(() => this.stop(), KEEP_TIME);
    }
  }

  private stop(): void {
    window.clearTimeout(this.keepTimer);
    this.keepTimer = undefined;
    const { canvas, enlarger } = this;

    if (!canvas || !enlarger) {
      return;
    }

    this.canvas = null;
    this.enlarger = null;
    this.isBusy = false;
    this.isDue = false;
    this.isLoaded = false;
    // a video still has its picture the next time
    this.isNew = this.picture instanceof HTMLVideoElement;
    canvas.remove();
    enlarger.close();
    sharpWatch.stop(this);
    setIsShown(this, false);
  }
}

/** Turns shares of a picture into its pixels. */
function partOf(
  { width, height }: Size,
  [left, top, right, bottom]: Box,
): Part {
  return {
    x: left * width,
    y: top * height,
    width: (right - left) * width,
    height: (bottom - top) * height,
  };
}

/** Whether there's a picture in it at all. */
function isReadable(source: PictureElement): boolean {
  return (
    !(source instanceof HTMLVideoElement) ||
    source.readyState >= HTMLMediaElement.HAVE_CURRENT_DATA
  );
}

/** A canvas is emptied even if it gets the size it has. */
function setSize(
  canvas: HTMLCanvasElement,
  width: number,
  height: number,
): void {
  if (canvas.width !== width) {
    canvas.width = width;
  }

  if (canvas.height !== height) {
    canvas.height = height;
  }
}
