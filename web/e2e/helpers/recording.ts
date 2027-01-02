/** A recording of two people, whom this device really finds in its pictures. */
import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import { fileURLToPath } from "node:url";
import type { Locator, Page } from "@playwright/test";
import { expect, type FrigateApp } from "../fixtures/frigate-test";
import type { SavedObjectAnswer } from "../../src/lib/browser-detection/identify";
import type { Sighting } from "../../src/lib/browser-detection/recording";
import type { RecordingCoverage } from "../../src/types/record";
import { placeOf } from "./place";
import {
  ANSWER,
  keepModel,
  type LookRequest,
  openPage,
  type Setup,
} from "./device-detection";

/**
 * A gray wall, with a red figure that walks to the right for 20 seconds and then back,
 * and a blue one that stays at the right. Made by ffmpeg from three lavfi sources of
 * 40 seconds with 10 pictures each, "color=0x808080:size=320x180", and for the figures
 * "color=0xc02020:size=32x72" and "color=0x2020c0:size=32x72", with
 *   overlay=x=256:y=36  and  overlay=x='16+12*(20-abs(20-t))':y=90
 *   -c:v libx264 -g 10 -bf 0 -movflags +frag_keyframe+empty_moov+default_base_moof
 * That's what cameras send. With VP9 and AV1, Chromium shows a picture from later on after
 * every third jump or so, see useRightPicture().
 */
const CLIP = readFileSync(
  resolve(
    fileURLToPath(import.meta.url),
    "../../fixtures/mock-data/recording.mp4",
  ),
);

/** What a player needs first, followed by a part for each second. */
const [HEADER, ...SECONDS] = splitClip();

/**
 * When it starts, in seconds since 1970. The page plays one hour after the other, so
 * it's far from the start of one in every time zone.
 */
export const START = Math.floor(Date.now() / 3_600_000 - 1) * 3600 + 600;
const END = START + SECONDS.length;

/**
 * The small video starts this many seconds earlier. Like those of a real camera, it can
 * only start with a complete picture, and there isn't one at every moment.
 */
const LEAD = 4;

export const WIDTH = 0.1;
const HEIGHT = 0.4;

/** The left side of the one who walks, as a share of the picture. */
export function walkerAt(second: number): number {
  return 0.05 + 0.0375 * (20 - Math.abs(20 - second));
}

/** The one who walks, as the server has saved them. */
export const SAM: SavedObjectAnswer = {
  id: "1700000000.5-walker",
  label: "person",
  name: "Sam",
  start_time: START,
  end_time: END,
  path: Array.from({ length: SECONDS.length / 2 + 1 }, (_, i) => [
    [walkerAt(2 * i) + WIDTH / 2, 0.5 + HEIGHT],
    START + 2 * i,
  ]),
  found_by: null,
  unusual: null,
};

/** Finds the figures by their colors. */
const WORKER = `
  ${ANSWER}
  const [WIDTH, HEIGHT] = [160, 90];
  const context = new OffscreenCanvas(WIDTH, HEIGHT).getContext("2d", {
    willReadFrequently: true,
  });
  /** Milliseconds for a look. */
  self.runTime = 5;
  /** Whether it only finds the one who walks. */
  self.isAlone = false;
  /** How many more looks don't work. */
  self.failures = 0;
  /** Whether the model takes until a test says so. */
  self.isSlowToLoad = false;

  function find(pixels, sign) {
    let [left, top, right, bottom] = [WIDTH, HEIGHT, 0, 0];

    for (let i = 0; i < WIDTH * HEIGHT; i++) {
      if ((pixels[4 * i] - pixels[4 * i + 2]) * sign > 80) {
        const [x, y] = [i % WIDTH, Math.floor(i / WIDTH)];
        [left, right] = [Math.min(left, x), Math.max(right, x + 1)];
        [top, bottom] = [Math.min(top, y), Math.max(bottom, y + 1)];
      }
    }

    const box = [left / WIDTH, top / HEIGHT, right / WIDTH, bottom / HEIGHT];
    return left < right ? [{ label: "person", score: 0.9, box }] : [];
  }

  self.onmessage = ({ data: request }) => {
    if (request.type === "load") {
      const device = { kind: "gpu", vendor: "apple", half: true };
      self.finishLoading = () => self.postMessage({ type: "loaded", device });

      if (!self.isSlowToLoad) {
        self.finishLoading();
      }

      return;
    }

    if (self.failures-- > 0) {
      const { id } = request;
      self.postMessage({ type: "detect-failed", id, message: "No memory" });
      return;
    }

    context.drawImage(request.picture, 0, 0, WIDTH, HEIGHT);
    request.picture.close();
    const { data } = context.getImageData(0, 0, WIDTH, HEIGHT);
    const { runTime, isAlone } = self;
    const objects = [...find(data, 1), ...(isAlone ? [] : find(data, -1))];
    setTimeout(() => answer(request, objects, { runTime }), runTime);
  };
`;

/** The same, for a device that isn't ready before `finishLoading`. */
export const SLOW_TO_LOAD = `${WORKER}\nself.isSlowToLoad = true;`;

type WorkerSettings = {
  runTime?: number;
  isAlone?: boolean;
  failures?: number;
};

type NoticedObject = { label: string; sightings: Sighting[]; id?: string };

export class RecordedWalk {
  /** What the server was asked to save. */
  readonly requests: NoticedObject[] = [];
  /** How it answers to that. */
  saveStatus = 200;

  /** @param gap How long nothing was recorded after its twentieth second, in seconds */
  constructor(
    private readonly app: FrigateApp,
    private readonly gap = 0,
  ) {}

  async install({ page }: FrigateApp) {
    await page.route("**/api/*/recordings**", (route) =>
      route.fulfill({ json: [] }),
    );
    await page.route("**/api/recordings/unavailable**", (route) =>
      route.fulfill({ json: [] }),
    );
    await page.route("**/api/*/recordings/coverage**", (route) => {
      const { searchParams } = new URL(route.request().url());
      const after = Number(searchParams.get("after"));
      const before = Number(searchParams.get("before"));
      return route.fulfill({ json: coverageDuring(after, before, this.gap) });
    });
    await page.route("**/vod/**", (route) => {
      const { pathname } = new URL(route.request().url());
      const [, second] = pathname.match(/(\d+)\.m4s$/) ?? [];
      const [, start] = pathname.match(/start\/([\d.]+)/) ?? [];

      if (start) {
        const first = Math.max(0, Number(start) - START);
        const body = playlistFrom(first, pathname.includes("/sub/"));
        return route.fulfill({
          contentType: "application/vnd.apple.mpegurl",
          body,
        });
      }

      const body = second ? SECONDS[Number(second)] : HEADER;
      return route.fulfill({ contentType: "video/mp4", body });
    });
    await page.route("**/api/front_door/objects**", (route) => {
      if (route.request().method() === "GET") {
        return route.fulfill({ json: [SAM] });
      }

      this.requests.push(route.request().postDataJSON());
      return route.fulfill({
        status: this.saveStatus,
        json: { success: this.saveStatus === 200, id: "1700000000.5-noticed" },
      });
    });
  }

  private get page(): Page {
    return this.app.page;
  }

  /** The boxes around the people. */
  get boxes() {
    return this.page.getByTestId("live-object-boxes").getByRole("button");
  }

  /** Around the one who walks, once they are recognized. */
  get sam() {
    return this.boxes.and(this.page.getByRole("button", { name: "Sam" }));
  }

  /** Around the one whom the server has missed. */
  get stranger() {
    return this.boxes.and(this.page.getByRole("button", { name: "Person" }));
  }

  get card() {
    return this.page.getByTestId("live-object-card");
  }

  /** How long the video is that's on screen, in seconds. */
  duration() {
    return this.page
      .locator("video")
      .evaluate((video: HTMLVideoElement) => video.duration);
  }

  /** The second of the clip that is on screen, which isn't a number while it loads. */
  async second() {
    // every video ends with the clip, whatever it starts with
    const left = await this.page
      .locator("video")
      .evaluate(
        (video: HTMLVideoElement) => video.duration - video.currentTime,
      );
    return SECONDS.length - left;
  }

  /** Go on with another second of the clip that's in the same video. */
  async jumpTo(second: number) {
    await this.page
      .locator("video")
      .evaluate((video: HTMLVideoElement, left) => {
        video.currentTime = video.duration - left;
      }, SECONDS.length - second);
  }

  isPaused() {
    return this.page
      .locator("video")
      .evaluate((video: HTMLVideoElement) => video.paused);
  }

  /** How far a box is from the one who walks, as a share of the picture's width. */
  async distanceTo(box: Locator) {
    const { left, rest } = await box.evaluate((element) => {
      const { e } = new DOMMatrix(getComputedStyle(element).transform);
      const { duration, currentTime } = document.querySelector("video")!;
      return {
        // it may just have been replaced by a new one
        left: element.isConnected ? e / element.parentElement!.clientWidth : -1,
        rest: duration - currentTime,
      };
    });
    return Math.abs(left - walkerAt(SECONDS.length - rest));
  }

  /** Have a closer look at the one whom the server has missed. */
  async chooseStranger() {
    // it takes a moment until it's clear who's who
    await expect(this.sam).toBeVisible();
    await this.stranger.click();
  }

  /** Let looks take some time, like on a slow device. */
  slowDown(runTime: number) {
    return this.tellWorker({ runTime });
  }

  /** Don't find anybody but the one who walks. */
  leaveAlone() {
    return this.tellWorker({ isAlone: true });
  }

  /** Let the next look fail. */
  failOnce() {
    return this.tellWorker({ failures: 1 });
  }

  /** The model is ready from now on, if it was slow to load. */
  async finishLoading() {
    const [worker] = this.page.workers();
    await worker.evaluate(() =>
      (self as unknown as { finishLoading(): void }).finishLoading(),
    );
  }

  /** What this device has looked at so far. */
  requestedLooks(): Promise<LookRequest[]> {
    const [worker] = this.page.workers();
    return worker.evaluate(
      () => (self as unknown as { requests: LookRequest[] }).requests,
    );
  }

  private async tellWorker(settings: WorkerSettings) {
    // the page may start another one at any time, for example with a lighter model
    await this.page.route("**/assets/detection.worker*.js", (route) =>
      route.fulfill({
        contentType: "text/javascript",
        body: `${WORKER}\nObject.assign(self, ${JSON.stringify(settings)});`,
      }),
    );
    const [worker] = this.page.workers();
    await worker.evaluate((settings) => {
      Object.assign(self, settings);
    }, settings);
  }

  private get speed() {
    return this.page.getByRole("button", { name: /^[\d.]+x$/ });
  }

  /** The bar with the buttons of the player. */
  get controls() {
    return this.speed.locator("..");
  }

  /** Make the buttons of the player appear, and stay there. */
  async showControls() {
    // something else may lie on the picture
    const { x, y } = await placeOf(this.page.locator("video"));

    if (this.app.isMobile) {
      // they are there for a moment whenever it starts to play
      await expect(this.speed).toBeHidden({ timeout: 10_000 });
      await this.page.touchscreen.tap(x + 20, y + 20);
    } else {
      await this.page.mouse.move(x + 20, y + 20);
    }

    await expect(this.speed).toBeVisible();
  }

  async playAt(rate: number) {
    await this.speed.click();
    await this.page
      .getByRole("menuitemradio", { name: `${rate}x`, exact: true })
      .click();
  }
}

/**
 * Play the recording from its fifth second on.
 *
 * @param setup What else there is, and whether there's a gap after the twentieth second
 */
export async function openRecording(
  app: FrigateApp,
  { gap, ...setup }: Setup & { gap?: number } = {},
): Promise<RecordedWalk> {
  const walk = new RecordedWalk(app, gap);
  await openPage(app, `/review?timestamp=front_door_${START + 5}`, {
    worker: WORKER,
    // which is needed to choose between two qualities
    cameras: {
      front_door: { record: { enabled: true, sub: { enabled: true } } },
    },
    ...setup,
    mock: async (page) => {
      await keepModel(page);
      await setup.mock?.(page);
      await walk.install(app);
    },
  });
  // the small video comes first. While the player loads the other one, jumps get lost
  await expect(async () => {
    expect(await walk.duration()).toBe(SECONDS.length);
    expect(await walk.second()).toBeGreaterThan(5);
  }).toPass({ timeout: 15_000 });
  return walk;
}

function splitClip(): Buffer[] {
  const starts = [0];

  for (let at = 0; at < CLIP.length; at += CLIP.readUInt32BE(at)) {
    // each second starts with the first of these, and the other one ends the file
    if (["moof", "mfra"].includes(CLIP.toString("latin1", at + 4, at + 8))) {
      starts.push(at);
    }
  }

  return starts.slice(1).map((end, i) => CLIP.subarray(starts[i], end));
}

function coverageDuring(
  after: number,
  before: number,
  gap: number,
): RecordingCoverage {
  const middle = START + 20;
  const spans = [
    { start_time: Math.max(START, after), end_time: Math.min(middle, before) },
    {
      start_time: Math.max(middle, after) + gap,
      end_time: Math.min(END, before) + gap,
    },
  ].filter(({ start_time, end_time }) => start_time < end_time);
  const timeline = spans.map((span) => ({
    ...span,
    duration: (span.end_time - span.start_time) * 1000,
  }));
  const [first, ...others] = timeline;

  const stream = {
    video_codec: "h264",
    audio_rate: null,
    audio_codec: null,
    has_audio: false,
    bitrate: 5000,
  };

  return {
    spans: spans.map((span) => ({ ...span, streams: ["main", "sub"] })),
    codecs_compatible: true,
    streams: { main: stream, sub: stream },
    timelines: {
      auto: timeline,
      main: timeline,
      sub: first
        ? [{ ...first, duration: first.duration + LEAD * 1000 }, ...others]
        : [],
    },
  };
}

function playlistFrom(first: number, isSmall: boolean): string {
  const seconds = SECONDS.map((_, i) => `#EXTINF:1,\n/vod/${i}.m4s`);
  return [
    "#EXTM3U",
    "#EXT-X-VERSION:7",
    "#EXT-X-TARGETDURATION:1",
    "#EXT-X-PLAYLIST-TYPE:VOD",
    '#EXT-X-MAP:URI="/vod/header.mp4"',
    ...(isSmall ? [...seconds.slice(-LEAD), "#EXT-X-DISCONTINUITY"] : []),
    ...seconds.slice(first),
    "#EXT-X-ENDLIST",
    "",
  ].join("\n");
}
