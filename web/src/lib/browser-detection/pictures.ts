/** Gets the pictures out of a player, as they appear. */
import { Clock } from "./clock";

export type PictureElement = HTMLVideoElement | HTMLCanvasElement;
type Picture = VideoFrame | ImageBitmap;

/** Players that draw on a canvas send this event right after they drew. */
export const DRAWN_EVENT = "picture-drawn";

/** Which of the pictures of a video it is. */
export type Moment = {
  /** Changes whenever the video starts anew, and its time with it. */
  video: number;
  /** When the picture is shown, in seconds from anywhere. */
  time: number;
};

export interface PictureFeed {
  /** The newest picture, or null if there's none since the last call. */
  take(): Promise<Picture | null>;
  /** Which one that was, null if the player can't tell. */
  readonly moment: Moment | null;
  close(): void;
}

/** Players skip small gaps on their own, which nobody notices, in seconds. */
export const MIN_JUMP = 0.5;

/** How long it may take browsers to tell about a jump, in milliseconds. */
const MAX_DELAY = 1000;

let videoCount = 0;

export function isVideo(element: PictureElement): element is HTMLVideoElement {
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
  // one that stands still may be there already
  private hasNewPicture = true;
  /** When it's shown, in seconds from the start of the video. */
  protected pictureTime: number;
  /** Where the video was before a jump that the browser hasn't told about yet. */
  private leap: { from: number; at: number } | null = null;
  /** Whether it has told about one, and there's no picture from there yet. */
  private isJumping = false;
  private number = ++videoCount;
  /** Whether the browser has told the time of a picture since the video started. */
  private isTimeKnown = false;
  /** Whether the last picture was from another video. */
  private isReplaced = false;
  moment: Moment | null = null;
  private readonly stopWatching: () => void;

  constructor(
    protected readonly video: HTMLVideoElement,
    onPicture: () => void,
  ) {
    this.pictureTime = video.currentTime;
    this.stopWatching = watchPictures(video, (time) => {
      this.hasNewPicture = true;

      if (this.isReplaced) {
        // times in another video mean something else, and no jump in it is known yet
        this.leap = null;
        this.isJumping = false;
      } else if (Math.abs(time - this.pictureTime) > MIN_JUMP) {
        this.leap = this.isJumping
          ? null
          : { from: this.pictureTime, at: performance.now() };
        this.isJumping = false;
      }

      this.pictureTime = time;
      this.isTimeKnown = true;
      this.isReplaced = false;
      onPicture();
    });
    video.addEventListener("loadstart", this.onStart);
  }

  private readonly onStart = () => {
    this.number = ++videoCount;
    this.isTimeKnown = false;
    this.isReplaced = true;
  };

  /**
   * The video goes on somewhere else, so wait for a picture from there.
   *
   * @returns How far that is from the last picture, in seconds
   */
  skip(): number {
    const wayFrom = (time: number) => Math.abs(time - this.video.currentTime);
    const { leap } = this;
    const way = wayFrom(this.pictureTime);
    this.leap = null;

    // browsers may show even some pictures before they tell that there's a jump
    if (
      leap &&
      performance.now() - leap.at < MAX_DELAY &&
      way < wayFrom(leap.from) / 2
    ) {
      this.hasNewPicture = true;
      return wayFrom(leap.from);
    }

    this.isJumping = way > MIN_JUMP;

    // if it leads to the place where it was, there may not be another picture
    if (this.isJumping) {
      this.hasNewPicture = false;
    }

    return way;
  }

  /** There's more to find out about the current picture, so hand it out once more. */
  repeat(): void {
    this.hasNewPicture = true;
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
    this.moment = this.isTimeKnown
      ? { video: this.number, time: this.pictureTime }
      : null;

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
    this.video.removeEventListener("loadstart", this.onStart);
  }
}

/** A recording, in which the time goes by as fast as it's played. */
export class RecordingFeed extends VideoFeed implements Clock {
  /** How far the clock is ahead of the time in the video, in milliseconds. */
  private lead = 0;
  /** What time it was when the clock was stopped, null while it's running. */
  private stoppedAt: number | null = null;

  now(): number {
    return this.stoppedAt ?? this.pictureTime * 1000 + this.lead;
  }

  /** When the picture on screen is shown, in seconds from the start of the video. */
  get second(): number {
    return this.pictureTime;
  }

  get isBlank(): boolean {
    return this.stoppedAt !== null;
  }

  /** Nothing is on screen until another video is there. */
  stop(): void {
    this.stoppedAt ??= this.now();
  }

  /** The other video is there, and it's this time in its picture. */
  goOn(now: number): void {
    this.lead = now - this.pictureTime * 1000;
    this.stoppedAt = null;
  }

  get pace(): number {
    const { paused, playbackRate } = this.video;
    return paused ? 0 : playbackRate;
  }
}

/** Call back for every picture that a video shows, with its time in seconds. */
export function watchPictures(
  video: HTMLVideoElement,
  onPicture: (time: number) => void,
): () => void {
  let handle: number;

  if ("requestVideoFrameCallback" in video) {
    const next = (_now: number, { mediaTime }: { mediaTime: number }) => {
      handle = video.requestVideoFrameCallback(next);
      onPicture(mediaTime);
    };
    handle = video.requestVideoFrameCallback(next);
    return () => video.cancelVideoFrameCallback(handle);
  }

  // older browsers don't tell, but the time goes on with every picture
  const element = video as HTMLVideoElement;
  let lastTime = -1;
  const check = () => {
    handle = requestAnimationFrame(check);

    if (element.readyState < HTMLMediaElement.HAVE_CURRENT_DATA) {
      // the first picture of another video may have the same time
      lastTime = -1;
    } else if (element.currentTime !== lastTime && !element.seeking) {
      lastTime = element.currentTime;
      onPicture(lastTime);
    }
  };
  handle = requestAnimationFrame(check);
  return () => cancelAnimationFrame(handle);
}

/** A canvas may be empty as soon as its player returns, so it's copied at once. */
class CanvasFeed implements PictureFeed {
  readonly moment = null;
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
