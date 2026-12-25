/** Gets the pictures out of a live player, as they appear. */

export type PictureElement = HTMLVideoElement | HTMLCanvasElement;
type Picture = VideoFrame | ImageBitmap;

/** Players that draw on a canvas send this event right after they drew. */
export const DRAWN_EVENT = "picture-drawn";

export interface PictureFeed {
  /** The newest picture, or null if there's none since the last call. */
  take(): Promise<Picture | null>;
  close(): void;
}

function isVideo(element: PictureElement): element is HTMLVideoElement {
  return element instanceof HTMLVideoElement;
}

/** The size of the picture itself, whatever the size it's shown at. */
export function resolutionOf(element: PictureElement): {
  width: number;
  height: number;
} {
  return isVideo(element)
    ? { width: element.videoWidth, height: element.videoHeight }
    : { width: element.width, height: element.height };
}

/** A video shows its current picture until the next one comes. */
class VideoFeed implements PictureFeed {
  private hasNewPicture = false;
  private readonly stopWatching: () => void;

  constructor(
    private readonly video: HTMLVideoElement,
    onPicture: () => void,
  ) {
    this.stopWatching = watchPictures(video, () => {
      this.hasNewPicture = true;
      onPicture();
    });
  }

  async take(): Promise<Picture | null> {
    const { video } = this;

    if (
      !this.hasNewPicture ||
      video.readyState < HTMLMediaElement.HAVE_CURRENT_DATA ||
      video.videoWidth === 0
    ) {
      return null;
    }

    this.hasNewPicture = false;

    // costs next to nothing, but only exists on pages with HTTPS
    if ("VideoFrame" in window) {
      try {
        return new VideoFrame(video);
      } catch {
        // some browsers can't do it for every kind of video
      }
    }

    return createImageBitmap(video);
  }

  close(): void {
    this.stopWatching();
  }
}

/** Call back for every picture that a video shows. */
function watchPictures(
  video: HTMLVideoElement,
  onPicture: () => void,
): () => void {
  let handle: number;

  if ("requestVideoFrameCallback" in video) {
    const next = () => {
      handle = video.requestVideoFrameCallback(next);
      onPicture();
    };
    handle = video.requestVideoFrameCallback(next);
    return () => video.cancelVideoFrameCallback(handle);
  }

  // older browsers don't tell, but the time goes on with every picture
  const element = video as HTMLVideoElement;
  let lastTime = -1;
  const check = () => {
    handle = requestAnimationFrame(check);

    if (element.currentTime !== lastTime) {
      lastTime = element.currentTime;
      onPicture();
    }
  };
  handle = requestAnimationFrame(check);
  return () => cancelAnimationFrame(handle);
}

/** A canvas may be empty as soon as its player returns, so it's copied at once. */
class CanvasFeed implements PictureFeed {
  private copy: Promise<ImageBitmap> | null = null;
  private lastCopyTime = 0;

  constructor(
    private readonly canvas: HTMLCanvasElement,
    private readonly interval: number,
    private readonly onPicture: () => void,
  ) {
    canvas.addEventListener(DRAWN_EVENT, this.onDrawn);
  }

  private readonly onDrawn = () => {
    const now = performance.now();

    if (now - this.lastCopyTime >= this.interval && this.canvas.width > 0) {
      this.drop();
      this.lastCopyTime = now;
      this.copy = createImageBitmap(this.canvas);
      this.copy.then(this.onPicture, () => undefined);
    }
  };

  async take(): Promise<Picture | null> {
    const { copy } = this;
    this.copy = null;
    return (await copy) ?? null;
  }

  private drop(): void {
    this.copy?.then(
      (picture) => picture.close(),
      () => undefined,
    );
    this.copy = null;
  }

  close(): void {
    this.canvas.removeEventListener(DRAWN_EVENT, this.onDrawn);
    this.drop();
  }
}

export function openPictureFeed(
  element: PictureElement,
  interval: number,
  onPicture: () => void,
): PictureFeed {
  return isVideo(element)
    ? new VideoFeed(element, onPicture)
    : new CanvasFeed(element, interval, onPicture);
}
