/** The page that brings the cameras to the front where something happens. */
import type { Locator, Page } from "@playwright/test";
import { expect, type FrigateApp } from "../fixtures/frigate-test";
import { BASE_CONFIG } from "../fixtures/mock-data/config";
import type { Unusual } from "../../src/lib/unusual";
import { type ApiMockOverrides, PLACEHOLDER_PNG } from "./api-mocker";
import { keepFromBefore } from "./kept";
import { installLiveVideos, VideoServer } from "./live-video";

/** The cameras that are always there. Others are like the one in the garage. */
const KNOWN: Record<string, object> = BASE_CONFIG.cameras;

/** The server's clock is so many seconds ahead of the one of this device. */
const LEAD = 3 * 60 * 60;

/** The server's time, in seconds. */
const serverTime = () => Date.now() / 1000 + LEAD;

/** Something on the review page that was over so many seconds ago. */
export function carAt(camera: string, secondsAgo: number) {
  const end_time = serverTime() - secondsAgo;
  return {
    id: "car",
    camera,
    severity: "alert",
    start_time: end_time - 20,
    end_time,
    data: { objects: ["car"], audio: [], sub_labels: [], detections: [] },
  };
}

/** What the server tells about an object, as far as it matters here. */
type News = {
  label?: string;
  sub_label?: [string, number] | null;
  recognized_license_plate?: [string, number] | null;
  stationary?: boolean;
  start_time?: number;
  max_severity?: "alert" | "detection" | null;
  unusual?: Unusual | null;
};

type Setup = ApiMockOverrides & {
  path?: string;
  /** Further mocks, which go before the default ones. */
  mock?: () => Promise<unknown>;
};

export class AutoViewPage {
  /** What the server says about itself. */
  version = "0.17.0-1234567";
  private waited = 0;
  private isAway = false;

  constructor(private readonly app: FrigateApp) {}

  get page() {
    return this.app.page;
  }

  get screen() {
    return this.page.getByTestId("auto-view");
  }

  camera(name: string): Locator {
    return this.screen.getByRole("group", { name });
  }

  /** The cameras in front. Those tell what goes on there. */
  get front(): Locator {
    return this.screen
      .getByRole("group")
      .filter({ has: this.page.getByRole("link") });
  }

  /** The server's time, in seconds. */
  get now(): number {
    return serverTime() + this.waited;
  }

  async open({ path = "/auto-view", mock, ...overrides }: Setup = {}) {
    const { app, page } = this;
    await page.clock.install();
    await app.installDefaults({ reviews: [], ...overrides });
    await page.route("**/api/version", (route) =>
      this.isAway
        ? route.fulfill({ status: 502 })
        : route.fulfill({
            contentType: "text/plain",
            headers: { date: new Date(this.now * 1000).toUTCString() },
            body: this.version,
          }),
    );
    await mock?.();
    await app.goto(path);
  }

  /** Let some time pass, in seconds. */
  async wait(seconds: number) {
    this.waited += seconds;
    await this.page.clock.fastForward(seconds * 1000);
  }

  /** Let time pass until something is so, but not so fast that a video can't follow. */
  async waitFor<T>(what: () => Promise<T>, value: T) {
    await expect
      .poll(
        async () => {
          await this.wait(1);
          return what();
        },
        { intervals: [1000], timeout: 30_000 },
      )
      .toEqual(value);
  }

  /** The server sees an object, or something new about it. */
  see(id: string, camera: string, news: News = {}) {
    this.tell("update", id, camera, news);
  }

  /** The server doesn't see it any more. */
  lose(id: string, camera: string, news: News = {}) {
    this.tell("end", id, camera, news);
  }

  async stopServer() {
    this.isAway = true;
    await this.app.ws.goAway();
  }

  startServer() {
    this.isAway = false;
    this.app.ws.comeBack();
  }

  async openSettings() {
    // any sign of life brings the buttons back
    await this.page.mouse.move(100, 100);
    await this.page.mouse.move(120, 120);
    await this.page.getByRole("button", { name: "Auto view settings" }).click();
    return this.page.getByRole("dialog", { name: "Auto view settings" });
  }

  /** Where the cameras are on the screen, once nothing moves any more. */
  async places(): Promise<Record<string, DOMRect>> {
    const cameras = this.screen.getByRole("group");
    await expect
      .poll(() =>
        cameras.evaluateAll((tiles) =>
          tiles.every((tile) => tile.getAnimations().length === 0),
        ),
      )
      .toBe(true);
    return Object.fromEntries(
      await cameras.evaluateAll((tiles) =>
        tiles.map((tile): [string, DOMRect] => [
          tile.getAttribute("aria-label")!,
          tile.getBoundingClientRect().toJSON(),
        ]),
      ),
    );
  }

  private tell(type: string, id: string, camera: string, news: News) {
    const after = {
      id,
      camera,
      label: "person",
      sub_label: null,
      stationary: false,
      start_time: this.now,
      max_severity: "alert",
      ...news,
    };
    this.app.ws.sendEvent({ type, before: after, after });
  }
}

/**
 * Let cameras play live.
 *
 * @param servers By the names of their streams
 * @returns Everything else that the page has asked for
 */
export async function installCameras(
  page: Page,
  servers: Record<string, VideoServer>,
): Promise<string[]> {
  const { others } = await installLiveVideos(page, servers);
  await page.route("**/api/*/latest.webp**", (route) =>
    route.fulfill({ contentType: "image/png", body: PLACEHOLDER_PNG }),
  );
  // these tests let the time pass faster than the videos come, which would soon count as
  // stuck otherwise
  await keepFromBefore(page, "liveFallbackTimeout:admin", 10);
  return others;
}

/** What the page has to know about streams that the server passes on. */
export const passOn = (streams: string[]) => ({
  streams: Object.fromEntries(
    streams.map((stream) => [stream, [`rtsp://camera/${stream}`]]),
  ),
  webrtc: { candidates: [], ice_servers: [] },
});

/** Open the page with cameras that play whenever they're asked to. */
export async function openPlayingAutoView(
  app: FrigateApp,
  cameras: string[],
  { config, mock }: Pick<Setup, "config" | "mock"> = {},
) {
  const servers = cameras.map((name): [string, VideoServer] => [
    name,
    Object.assign(new VideoServer(), { startsItself: true }),
  ]);
  // the page thinks again about how to play a camera when it knows more
  const metadata = app.page.waitForResponse("**/api/go2rtc/streams/**");
  const view = await openAutoView(app, {
    config: {
      ...config,
      go2rtc: passOn(cameras),
      cameras: Object.fromEntries(
        cameras.map((name) => [
          name,
          {
            ...(name in KNOWN ? {} : { ...KNOWN.garage, name }),
            live: { streams: { [name]: name } },
          },
        ]),
      ),
    },
    mock: async () => {
      await installCameras(app.page, Object.fromEntries(servers));
      await mock?.();
    },
  });
  await metadata;
  return view;
}

/** Open the page, and wait until it listens to the server. */
export async function openAutoView(app: FrigateApp, setup: Setup = {}) {
  const view = new AutoViewPage(app);
  await view.open(setup);
  await expect(view.screen).toContainText("All quiet");
  return view;
}
