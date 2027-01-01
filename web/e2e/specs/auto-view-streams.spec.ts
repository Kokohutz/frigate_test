/**
 * How much detail the auto view shows. The large streams of all cameras at once would be
 * too much for most devices, so only a camera in front gets its own, once that plays.
 */
import type { Locator, Page } from "@playwright/test";
import { test, expect, type FrigateApp } from "../fixtures/frigate-test";
import {
  type AutoViewPage,
  installCameras,
  openAutoView,
  passOn,
} from "../helpers/auto-view";
import { keepFromBefore } from "../helpers/kept";
import { VideoServer } from "../helpers/live-video";

const INPUTS = [
  { path: "rtsp://127.0.0.1:8554/front_door", roles: ["record"] },
  { path: "rtsp://127.0.0.1:8554/front_door_sub", roles: ["detect"] },
];

/** A camera with two streams. The small one is for finding objects. */
class FrontDoor {
  constructor(
    readonly view: AutoViewPage,
    readonly small: VideoServer,
    readonly large: VideoServer,
    /** What was asked for besides those. */
    readonly others: string[],
  ) {}

  get tile(): Locator {
    return this.view.camera("Front Door");
  }

  /** What can be seen of it. */
  get video(): Locator {
    return this.tile.locator("video:visible");
  }

  get second(): Promise<number> {
    return this.video.evaluate((video: HTMLVideoElement) => video.currentTime);
  }

  /** Something happens there, so it comes to the front. */
  come() {
    this.view.see("1", "front_door");
  }

  /** Nothing happens there anymore, so it goes back after a while. */
  async go() {
    this.view.lose("1", "front_door");
    await expect(this.view.front).toContainText("a moment ago");
    await this.view.waitFor(() => this.view.front.count(), 0);
  }

  /** A connection of one of the streams is there, and plays. */
  async play(server: VideoServer, number = 1) {
    await expect.poll(() => server.connections.length).toBe(number);
    server.connections[number - 1].play();
    await this.expectToPlay();
  }

  async expectToPlay() {
    await expect(this.video).toHaveCount(1);
    // another video starts at 0, so it's only compared with the last time
    let last = Infinity;
    await expect
      .poll(async () => {
        const second = await this.second;
        const goesOn = second > last;
        last = second;
        return goesOn;
      })
      .toBe(true);
  }

  /** From now on, notes whenever its picture isn't there, however short that is. */
  async watch() {
    await this.tile.evaluate((tile) => {
      const shown = () =>
        [...tile.querySelectorAll("video")].filter(
          (video) => video.checkVisibility() && video.readyState >= 2,
        );
      shown()[0].dataset.isFirst = "true";
      tile.dataset.gaps = "0";
      new MutationObserver(() => {
        if (shown().length !== 1) {
          tile.dataset.gaps = String(Number(tile.dataset.gaps) + 1);
        }
      }).observe(tile, {
        ...{ subtree: true, childList: true, attributes: true },
        attributeFilter: ["class"],
      });
    });
  }

  /** @param isFirst Whether it's still the video from when that has begun */
  async expectNoGap({ isFirst }: { isFirst: boolean }) {
    await this.expectToPlay();
    expect(await this.video.getAttribute("data-is-first")).toBe(
      isFirst ? "true" : null,
    );
    expect(await this.tile.getAttribute("data-gaps")).toBe("0");
  }
}

async function openFrontDoor(
  app: FrigateApp,
  {
    large = new VideoServer(),
    path = undefined as string | undefined,
    /** What the device is like. */
    setUp = undefined as ((page: Page) => Promise<unknown>) | undefined,
  } = {},
): Promise<FrontDoor> {
  const { page } = app;
  const small = new VideoServer();
  let others: string[] = [];
  // the page thinks again about how to play a camera when it knows more
  const metadata = page.waitForResponse("**/api/go2rtc/streams/**");
  const view = await openAutoView(app, {
    ...(path && { path }),
    config: {
      go2rtc: passOn(["front_door", "front_door_sub"]),
      cameras: {
        front_door: {
          live: { streams: { Small: "front_door_sub" } },
          ffmpeg: { inputs: INPUTS },
        },
      },
    },
    mock: async () => {
      const servers = { front_door: large, front_door_sub: small };
      others = await installCameras(page, servers);
      await setUp?.(page);
    },
  });
  await metadata;
  return new FrontDoor(view, small, large, others);
}

test.describe("A camera in the auto view @high @mobile", () => {
  test("gets its large stream in front, without a gap", async ({
    frigateApp,
  }) => {
    const door = await openFrontDoor(frigateApp);
    const { small, large, others } = door;
    frigateApp.ws.send("front_door/motion", "ON");
    await door.play(small);
    await door.watch();
    expect(large.connections).toHaveLength(0);

    door.come();
    await expect.poll(() => large.connections.length).toBe(1);
    await door.expectNoGap({ isFirst: true });
    await door.play(large);
    await expect.poll(() => small.connections[0].isOpen).toBe(false);
    await door.expectNoGap({ isFirst: false });

    await door.go();
    await expect.poll(() => small.connections.length).toBe(2);
    await door.expectNoGap({ isFirst: false });
    expect(large.connections[0].isOpen).toBe(true);
    await door.play(small, 2);
    await expect.poll(() => large.connections[0].isOpen).toBe(false);
    await door.expectNoGap({ isFirst: false });
    expect(others).toEqual([]);
  });

  test("goes on with the small one if it goes back before that", async ({
    frigateApp,
  }) => {
    const door = await openFrontDoor(frigateApp);
    const { small, large } = door;
    frigateApp.ws.send("front_door/motion", "ON");
    await door.play(small);
    await door.watch();
    door.come();
    await expect.poll(() => large.connections.length).toBe(1);

    await door.go();
    await expect.poll(() => large.connections[0].isOpen).toBe(false);
    await door.expectNoGap({ isFirst: true });
    expect(small.connections).toHaveLength(1);
  });

  test("keeps the small one if the large one doesn't come, and tries it again later", async ({
    frigateApp,
  }) => {
    const door = await openFrontDoor(frigateApp);
    const { small, large, others } = door;
    large.isDown = true;
    door.come();
    await door.play(small);
    await door.watch();
    const videos = door.tile.locator("video");
    await expect(videos).toHaveCount(2);
    await door.view.waitFor(() => videos.count(), 1);
    expect(large.refused).toBeGreaterThan(1);
    await door.expectNoGap({ isFirst: true });

    await door.go();
    await door.view.wait(61);
    large.isDown = false;
    door.come();
    await door.play(small, 2);
    await door.play(large);
    await expect.poll(() => small.connections[1].isOpen).toBe(false);
    expect(others).toEqual([]);
  });

  test("gets the small one again if the large one breaks", async ({
    frigateApp,
  }) => {
    const door = await openFrontDoor(frigateApp);
    const { small, large, others } = door;
    door.come();
    await door.play(small);
    await door.play(large);
    await expect.poll(() => small.connections[0].isOpen).toBe(false);

    large.isDown = true;
    await large.connections[0].hangUp();
    await expect(door.video).toHaveCount(0);
    await expect(door.tile.locator("img")).toBeVisible();
    await door.view.waitFor(async () => small.connections.length, 2);
    await door.play(small, 2);
    expect(others).toEqual([]);
  });

  test("leaves it at the small one if the browser can't play the other", async ({
    frigateApp,
  }) => {
    // what comes for a camera with H.265, which not every browser knows
    const large = new VideoServer("mp4a.40.2");
    const door = await openFrontDoor(frigateApp, { large });
    const { small } = door;
    door.come();
    await door.play(small);
    await expect.poll(() => large.connections.length).toBe(1);
    await expect(door.tile.locator("video")).toHaveCount(1);

    await door.go();
    await door.view.wait(61);
    door.come();
    await door.play(small, 2);
    expect(large.connections).toHaveLength(1);
  });

  test("leaves it at the small one if the browser is to save data", async ({
    frigateApp,
  }) => {
    const door = await openFrontDoor(frigateApp, {
      setUp: (page) =>
        page.addInitScript(() =>
          Object.defineProperty(navigator, "connection", {
            value: { saveData: true },
          }),
        ),
    });
    door.come();
    await door.play(door.small);
    expect(door.large.connections).toHaveLength(0);
  });

  for (const size of ["small", "large"] as const) {
    test(`keeps its ${size} stream if somebody has chosen that one`, async ({
      frigateApp,
    }) => {
      const streamName = size === "small" ? "front_door_sub" : "front_door";
      const door = await openFrontDoor(frigateApp, {
        path: "/auto-view?group=outdoor",
        setUp: (page) =>
          keepFromBefore(page, "streaming-settings:admin", {
            outdoor: {
              front_door: {
                ...{ streamName, streamType: "smart" },
                ...{ compatibilityMode: false, playAudio: false, volume: 1 },
              },
            },
          }),
      });
      door.come();
      await door.play(door[size]);
      const other = size === "small" ? door.large : door.small;
      expect(other.connections).toHaveLength(0);
    });
  }
});
