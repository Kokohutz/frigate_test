/**
 * Tells the server everything that this device tracks in a live picture.
 *
 * The server only wants to know that if it can rest meanwhile. That takes every look,
 * also those that show nobody, with the time that its picture has in the video.
 */
import type { Moment } from "./pictures";
import { serverLink } from "./serverLink";
import type { FollowedObject } from "./tracker";

/** The server has fewer pictures per second itself, so there's no use in more looks. */
const MIN_INTERVAL = 0.15;
/** What the server takes at once. There are only more if the page was held up. */
const MAX_LOOKS = 12;

export class LiveTracks {
  /** The number of the video that the server has heard about, null if there's none. */
  private video: number | null = null;
  private looks: [time: number, objects: FollowedObject[]][] = [];
  private copy: [time: number, pixels: Uint8Array] | null = null;
  private lastTime = -Infinity;

  constructor(private readonly camera: string) {}

  /** Whether the next look should come with a tiny copy of the picture. */
  get wantsCopy(): boolean {
    return serverLink.wantsTracks(this.camera) && this.copy === null;
  }

  /**
   * Take in a look.
   *
   * @param moment Which picture it was, null if nobody knows
   * @param objects Everything that is followed there
   * @param copy The tiny copy, if there is one
   */
  note(
    moment: Moment | null,
    objects: FollowedObject[],
    copy: Uint8Array | null,
  ): void {
    if (
      !moment ||
      !serverLink.wantsTracks(this.camera) ||
      // a look that was still going on when the page was hidden
      document.hidden
    ) {
      return;
    }

    const { video, time } = moment;

    if (video !== this.video) {
      this.video = video;
      this.forget();
      this.lastTime = -Infinity;
    }

    if (copy) {
      this.copy = [time, copy];
    }

    if (Math.abs(time - this.lastTime) >= MIN_INTERVAL) {
      this.looks.push([time, objects]);
      this.lastTime = time;
    }
  }

  /** Tell what was noted since the last time. */
  tell(): void {
    if (this.video !== null && this.looks.length > 0) {
      serverLink.tellTracks(this.camera, {
        video: this.video,
        looks: this.looks.slice(-MAX_LOOKS),
        copy: this.copy,
      });
    }

    this.forget();
  }

  /** Tell that the picture isn't shown anymore, for now at least. */
  end(): void {
    if (this.video !== null) {
      serverLink.tellTracks(this.camera, {
        video: this.video,
        looks: [],
        copy: null,
        isOver: true,
      });
    }

    this.video = null;
    this.forget();
  }

  private forget(): void {
    this.looks = [];
    this.copy = null;
  }
}
