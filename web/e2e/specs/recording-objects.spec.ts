/**
 * The objects that this device finds in a recording: their boxes, which of them the
 * server has saved, and saving those that it has missed.
 *
 * The recording is a real one, and a stand-in for the model finds the two people in it
 * by their colors. So the boxes are only right if everything in between is.
 */
import type { Locator } from "@playwright/test";
import { test, expect, type FrigateApp } from "../fixtures/frigate-test";
import { BROKEN_WORKER } from "../helpers/device-detection";
import {
  openRecording,
  type RecordedWalk,
  SAM,
  SLOW_TO_LOAD,
  START,
} from "../helpers/recording";
import { zoomInOn } from "../helpers/zoom";
import type { Box } from "../../src/lib/browser-detection/boxes";
import {
  Identifier,
  type SavedObject,
} from "../../src/lib/browser-detection/identify";
import {
  ObjectTracker,
  type TrackedObject,
} from "../../src/lib/browser-detection/tracker";
import { RecordingFeed } from "../../src/lib/browser-detection/pictures";
import type { Place } from "../../src/lib/paths/way";

const SHOW_BOXES = "Show boxes around objects";
const HIDE_BOXES = "Hide the boxes around objects";
const TOO_FAST = "Waits for a slower speed, this device can't keep up";
const AUTO_ZOOM = "Zoom in on what moves";

/** As a share of the picture's width, in which people are 0.1 wide. */
const CLOSE = 0.03;

function buttonOf({ page }: FrigateApp, name: string) {
  return page.getByRole("button", { name, exact: true });
}

const alternating = (count: number) =>
  Array.from({ length: count }, (_, i) => i % 2 === 0);

test.describe("Objects in a recording @high @mobile", () => {
  test("have boxes, which tell who's saved and who it is", async ({
    frigateApp,
  }) => {
    const walk = await openRecording(frigateApp);
    await expect(walk.boxes).toHaveCount(2);
    await expect(walk.sam).toHaveAttribute("data-saved", "true");
    await expect(walk.stranger).toHaveAttribute("data-saved", "false");

    // they walk a few steps
    for (const second of [8, 9, 10]) {
      await expect.poll(() => walk.second()).toBeGreaterThan(second);
      await expect.poll(() => walk.distanceTo(walk.sam)).toBeLessThan(CLOSE);
    }
  });

  test("are found again after a jump, also while it's paused", async ({
    frigateApp,
  }) => {
    const { keyboard } = frigateApp.page;
    const walk = await openRecording(frigateApp);
    await expect(walk.boxes).toHaveCount(2);

    await keyboard.press("Space");
    await expect.poll(() => walk.isPaused()).toBe(true);
    const before = await walk.second();
    await keyboard.press("ArrowRight");

    await expect.poll(() => walk.second()).toBeCloseTo(before + 10);
    await expect(walk.boxes).toHaveCount(2);
    await expect.poll(() => walk.distanceTo(walk.sam)).toBeLessThan(CLOSE);
    await expect(walk.sam).toHaveCSS("opacity", "1");
    expect(await walk.isPaused()).toBe(true);
  });

  test("are looked for more closely where somebody has moved in", async ({
    frigateApp,
  }) => {
    const { page } = frigateApp;
    const walk = await openRecording(frigateApp);
    await expect(walk.boxes).toHaveCount(2);
    await page.keyboard.press("Space");
    await expect.poll(() => walk.isPaused()).toBe(true);
    const closeUps = async () =>
      (await walk.requestedLooks()).at(-1)?.closeUps ?? [];
    expect(await closeUps()).toEqual([]);

    // on the one who doesn't walk, in a picture that stands still
    const place: Place = [0.85, 0.4];
    await zoomInOn(frigateApp, page.locator("video"), place);
    await expect.poll(closeUps).toHaveLength(1);
    const [[left, top, right, bottom]] = await closeUps();
    expect(left).toBeLessThan(place[0]);
    expect(right).toBeGreaterThan(place[0]);
    expect(top).toBeLessThan(place[1]);
    expect(bottom).toBeGreaterThan(place[1]);
    expect(right - left).toBeLessThan(0.8);
    await expect(walk.stranger).toBeVisible();

    await page.getByTestId("zoom-map").click();
    await expect(page.getByTestId("zoom-map")).toBeHidden();
    const { length } = await walk.requestedLooks();
    // that picture is known already, so nothing may come. Otherwise, it would by then
    await page.waitForTimeout(500); // e2e-lint-allow
    expect(await walk.requestedLooks()).toHaveLength(length);
  });

  test("are looked for everywhere once it's stopped, even by a slow device", async ({
    frigateApp,
  }) => {
    const { page } = frigateApp;
    const walk = await openRecording(frigateApp);
    await expect(walk.boxes).toHaveCount(2);
    const video = page.locator("video");

    // it has no time for two looks at once while the video is playing
    await walk.slowDown(40);
    await zoomInOn(frigateApp, video, [0.85, 0.4]);
    // each picture stays long enough for a single one
    await video.evaluate((video: HTMLVideoElement) => {
      video.playbackRate = 0.5;
    });
    const isPartial = async () =>
      (await walk.requestedLooks()).slice(-12).map((look) => look.isPartial);
    await expect.poll(isPartial).toEqual(alternating(12));

    await page.keyboard.press("Space");
    await expect.poll(() => walk.isPaused()).toBe(true);
    await expect
      .poll(async () => (await walk.requestedLooks()).at(-1))
      .toEqual({ isPartial: false, closeUps: [expect.any(Array)] });
  });

  test("are looked for closely if it's stopped before the model is ready", async ({
    frigateApp,
  }) => {
    const { page } = frigateApp;
    const walk = await openRecording(frigateApp, { worker: SLOW_TO_LOAD });
    await page.keyboard.press("Space");
    await expect.poll(() => walk.isPaused()).toBe(true);
    await zoomInOn(frigateApp, page.locator("video"), [0.85, 0.4]);
    await walk.finishLoading();

    await expect(walk.boxes).toHaveCount(2);
    expect(await walk.requestedLooks()).toEqual([
      { isPartial: false, closeUps: [expect.any(Array)] },
    ]);
  });

  test("are looked for again if that doesn't work the first time", async ({
    frigateApp,
  }) => {
    const { keyboard } = frigateApp.page;
    const walk = await openRecording(frigateApp);
    await expect(walk.boxes).toHaveCount(2);
    await keyboard.press("Space");
    await expect.poll(() => walk.isPaused()).toBe(true);
    const before = await walk.second();

    await walk.failOnce();
    await keyboard.press("ArrowRight");
    await expect.poll(() => walk.second()).toBeCloseTo(before + 10);
    await expect(walk.boxes).toHaveCount(2);
    await expect.poll(() => walk.distanceTo(walk.sam)).toBeLessThan(CLOSE);
  });

  test("stay the chosen ones after a jump", async ({ frigateApp }) => {
    const { keyboard } = frigateApp.page;
    const walk = await openRecording(frigateApp);
    await walk.sam.click();
    await expect(walk.card).toContainText("Sam");
    await expect(walk.card).toContainText("90% sure");
    await expect(walk.card.getByRole("link")).toHaveAttribute(
      "href",
      new RegExp(`/explore\\?event_id=${SAM.id}$`),
    );

    await keyboard.press("ArrowRight");
    await expect.poll(() => walk.second()).toBeGreaterThan(15);
    await expect(walk.sam).toHaveAttribute("aria-pressed", "true");
    // the server has watched them from the start
    await expect(walk.card).toContainText(/here for 1\d s/);

    await walk.sam.click();
    await expect(walk.card).toBeHidden();
  });

  test("can be chosen in the moment of a jump", async ({ frigateApp }) => {
    const walk = await openRecording(frigateApp);
    await expect(walk.boxes).toHaveCount(2);

    // until the next picture is drawn, the boxes from before are still there, unless the
    // player has just loaded the other quality
    const chooseDuringJump = (box: Locator) =>
      box.evaluate(
        (box: HTMLElement) =>
          new Promise<boolean>((resolve) => {
            const video = document.querySelector("video")!;
            const onJump = () => {
              resolve(box.isConnected);
              box.click();
            };
            video.addEventListener("seeking", onJump, { once: true });
            video.currentTime += 3;
          }),
      );

    await expect.poll(() => chooseDuringJump(walk.sam)).toBe(true);
    await expect(walk.card).toContainText("Sam");
    await expect(walk.sam).toHaveAttribute("aria-pressed", "true");
    await walk.sam.click();
    await expect(walk.card).toBeHidden();

    // without a name that the server knows, nobody can tell who it was
    await expect.poll(() => chooseDuringJump(walk.stranger)).toBe(true);
    await expect(walk.boxes).toHaveCount(2);
    await expect(walk.card).toBeHidden({ timeout: 500 });
  });
});

test.describe("A busy computer @high", () => {
  test("doesn't lose what somebody does after they were saved", async ({
    frigateApp,
  }) => {
    const { page } = frigateApp;
    // the browser shows a few pictures before it tells that there was a jump
    await page.addInitScript(() => {
      window.addEventListener(
        "seeking",
        (event) => {
          if (event.isTrusted && "isBusy" in window) {
            event.stopImmediatePropagation();
            const { target } = event;
            setTimeout(() => target!.dispatchEvent(new Event("seeking")), 300);
          }
        },
        true,
      );
    });
    const walk = await openRecording(frigateApp);
    await walk.chooseStranger();
    await walk.card.getByRole("button", { name: "Save" }).click();
    await expect(walk.stranger).toHaveAttribute("data-saved", "true");
    const saved = await walk.second();
    await expect.poll(() => walk.second()).toBeGreaterThan(saved + 1);
    expect(walk.requests).toHaveLength(1);

    await page.evaluate(() => Object.assign(window, { isBusy: true }));
    await walk.jumpTo(20);
    await expect.poll(() => walk.requests.length).toBe(2);
    const end = walk.requests[1].sightings.at(-1)![0];
    expect(end).toBeGreaterThan(walk.requests[0].sightings.at(-1)![0]);
    await expect(walk.card).toBeHidden();
    await expect(walk.boxes).toHaveCount(2);
  });
});

test.describe("What's known about jumps @high @mobile", () => {
  /** A video that shows pictures whenever the test wants it to. */
  class FakeVideo extends EventTarget {
    currentTime = 0;
    private show: (now: number, about: { mediaTime: number }) => void = () =>
      undefined;

    requestVideoFrameCallback(show: FakeVideo["show"]): number {
      this.show = show;
      return 1;
    }

    play(...times: number[]): void {
      for (const time of times) {
        this.show(0, { mediaTime: time });
      }
    }
  }

  const open = () => {
    const video = new FakeVideo();
    const feed = new RecordingFeed(
      video as unknown as HTMLVideoElement,
      () => undefined,
    );
    video.play(0, 0.1);
    return { video, feed };
  };

  test("a picture from there may come before or after the browser's word", () => {
    const { video, feed } = open();
    video.currentTime = 20;
    expect(feed.skip()).toBeCloseTo(19.9);
    video.play(20, 20.1);
    video.currentTime = 40;
    video.play(40, 40.1);
    expect(feed.skip()).toBeCloseTo(19.9);
  });

  test("another video doesn't show what an earlier jump led to", () => {
    const { video, feed } = open();
    video.currentTime = 20;
    feed.skip();
    // its quality changes before there's a picture from there
    video.dispatchEvent(new Event("loadstart"));
    video.play(20, 20.1);
    video.currentTime = 40;
    video.play(40, 40.1);
    expect(feed.skip()).toBeCloseTo(19.9);
  });
});

// iPhones have another engine that doesn't need this
test.describe("A picture from later on after a jump @high", () => {
  test.skip(({ frigateApp }) => frigateApp.isMobile, "iPhones don't do that");

  /** Lets the page believe that wrong pictures are shown, as Chromium sometimes does. */
  async function prepare({ page }: FrigateApp) {
    await page.addInitScript(() => {
      /** How often it has jumped to where it was anyway, and when that helps. */
      const state = { repeats: 0, needed: 0 };
      Object.assign(window, { state });

      const { prototype } = HTMLVideoElement;
      const time = Object.getOwnPropertyDescriptor(
        HTMLMediaElement.prototype,
        "currentTime",
      )!;
      const callbacks = new Map<number, VideoFrameRequestCallback>();
      let lastHandle = 0;
      let mediaTime = 0;
      let hasJumped = false;

      Object.defineProperty(prototype, "currentTime", {
        ...time,
        set(second: number) {
          // hls.js makes tiny ones that are larger than this
          state.repeats += Math.abs(second - this.currentTime) < 0.05 ? 1 : 0;
          hasJumped = true;
          time.set!.call(this, second);
        },
      });
      prototype.requestVideoFrameCallback = (callback) => {
        callbacks.set(++lastHandle, callback);
        return lastHandle;
      };
      prototype.cancelVideoFrameCallback = (handle) => {
        callbacks.delete(handle);
      };

      requestAnimationFrame(function show(now) {
        requestAnimationFrame(show);
        const video = document.querySelector("video");

        if (!video || video.readyState === video.HAVE_NOTHING) {
          return;
        }

        if (state.repeats < state.needed) {
          // it may be there even before the jump is over, and then stands still
          if (!hasJumped) {
            return;
          }

          mediaTime = video.currentTime + 7;
        } else if (video.seeking) {
          return;
        } else if (!hasJumped) {
          mediaTime = video.currentTime;
        }

        // the first news after a jump are still about the picture from before
        hasJumped = false;
        const waiting = [...callbacks.values()];
        callbacks.clear();
        waiting.forEach((callback) =>
          callback(now, { mediaTime } as VideoFrameCallbackMetadata),
        );
      });
    });

    return {
      /** @param needed How many more jumps it takes until the right picture is shown */
      jump: (second: number, needed: number) =>
        page.evaluate(
          ({ second, needed }) => {
            const { state } = window as unknown as { state: object };
            Object.assign(state, { repeats: 0, needed });
            document.querySelector("video")!.currentTime = second;
          },
          { second, needed },
        ),
      countRepeats: () =>
        page.evaluate(
          () =>
            (window as unknown as { state: { repeats: number } }).state.repeats,
        ),
    };
  }

  test("is replaced by the right one", async ({ frigateApp }) => {
    const { jump, countRepeats } = await prepare(frigateApp);
    const walk = await openRecording(frigateApp);
    await expect(walk.boxes).toHaveCount(2);

    await jump(12, 2);
    await expect.poll(() => walk.second()).toBeGreaterThan(13);
    expect(await countRepeats()).toBe(2);
    await expect(walk.boxes).toHaveCount(2);
    await expect.poll(() => walk.distanceTo(walk.sam)).toBeLessThan(CLOSE);

    // nothing is wrong after these, ahead and back
    for (const second of [30, 8]) {
      await jump(second, 0);
      await expect.poll(() => walk.second()).toBeGreaterThan(second + 1);
      expect(await countRepeats()).toBe(0);
    }
  });

  test("stays if nothing helps", async ({ frigateApp }) => {
    const { jump, countRepeats } = await prepare(frigateApp);
    const walk = await openRecording(frigateApp);

    await jump(12, 100);
    await expect.poll(countRepeats).toBe(10);
    await expect.poll(() => walk.second()).toBeGreaterThan(14);
    expect(await countRepeats()).toBe(10);

    // once there has been a right one again, it's worth trying
    await jump(30, 0);
    await expect.poll(() => walk.second()).toBeGreaterThan(31);
    await jump(20, 1);
    await expect.poll(() => walk.second()).toBeGreaterThan(21);
    expect(await countRepeats()).toBe(1);
  });
});

test.describe("A recording without a preview of its hour @high @mobile", () => {
  test("plays like any other", async ({ frigateApp }) => {
    const { page } = frigateApp;
    // the last two hours may still get one, so let it be older
    await page.clock.install({ time: Date.now() + 5 * 3_600_000 });
    const walk = await openRecording(frigateApp);
    await expect(walk.boxes).toHaveCount(2);

    // it starts at second 5, and the mark in the timeline goes along
    const mark = page.getByRole("scrollbar").filter({ hasText: /:10:\d\d/ });
    await expect(mark).toHaveText(/:10:(0[7-9]|[1-3]\d)/);
    await walk.showControls();
    await expect(buttonOf(frigateApp, HIDE_BOXES)).toBeVisible();
  });
});

/** Let the small video load once the returned function is called, and not before. */
async function holdSmallVideo({ page }: FrigateApp): Promise<() => void> {
  let goOn = () => {};
  const isReady = new Promise<void>((resolve) => (goOn = resolve));
  await page.route("**/vod/front_door/sub/**", async (route) => {
    await isReady;
    await route.fallback();
  });
  return goOn;
}

/** The names at the first boxes that appear. */
async function waitForNames(): Promise<(string | null)[]> {
  for (;;) {
    const boxes = document.querySelectorAll(
      "[data-testid='live-object-boxes'] button",
    );

    if (boxes.length > 0) {
      return [...boxes].map((box) => box.getAttribute("aria-label")).sort();
    }

    await new Promise(requestAnimationFrame);
  }
}

/** Counts the boxes as soon as the page had the time to notice that the video is gone. */
function countBoxesOnBlank(video: HTMLElement): Promise<number> {
  return new Promise((resolve) => {
    video.addEventListener(
      "emptied",
      async () => {
        for (let i = 0; i < 3; i++) {
          await new Promise(requestAnimationFrame);
        }

        resolve(
          document.querySelectorAll("[data-testid='live-object-boxes'] button")
            .length,
        );
      },
      { once: true },
    );
  });
}

/**
 * The player jumps twice to the place where another video goes on. If the computer is
 * busy, the browser may only tell about it when the picture is on screen already.
 */
async function tellLateAboutJump(video: Element) {
  const { readyState, seeking } = video as HTMLVideoElement;

  if (readyState < HTMLMediaElement.HAVE_CURRENT_DATA || seeking) {
    await new Promise((resolve) =>
      video.addEventListener("seeked", resolve, { once: true }),
    );
  }

  // the picture comes right after that
  await new Promise((resolve) => setTimeout(resolve, 300));
  video.dispatchEvent(new Event("seeking"));
  video.dispatchEvent(new Event("seeked"));
}

/** Play the recording in another quality, and wait until it goes on for a while. */
async function changeQuality(
  app: FrigateApp,
  walk: RecordedWalk,
  stream: "main" | "sub",
) {
  await walk.showControls();
  await buttonOf(app, "Quality").click();
  // while the other one loads, it seems to be at the very start
  const before = await walk.second();
  const playlist = app.page.waitForRequest(`**/vod/front_door/${stream}/**`);
  await app.page
    .getByRole("menuitemradio", {
      name: stream === "main" ? "Original" : "Low",
    })
    .click();
  await playlist;
  await expect.poll(() => walk.second()).toBeGreaterThan(before + 1);
}

test.describe("Another quality of a recording @high", () => {
  test("has the same objects", async ({ frigateApp }) => {
    test.skip(
      frigateApp.isMobile,
      "Phones have it in a menu that covers the picture",
    );
    const walk = await openRecording(frigateApp);
    await walk.sam.click();
    await expect(walk.card).toContainText("Sam");
    await changeQuality(frigateApp, walk, "sub");

    await expect(walk.sam).toHaveAttribute("aria-pressed", "true");
    await expect(walk.boxes).toHaveCount(2);
    await expect.poll(() => walk.distanceTo(walk.sam)).toBeLessThan(CLOSE);
  });

  test("goes on with somebody whom the server doesn't know", async ({
    frigateApp,
  }) => {
    test.skip(
      frigateApp.isMobile,
      "Phones have it in a menu that covers the picture",
    );
    const walk = await openRecording(frigateApp);
    await walk.chooseStranger();
    await expect(walk.card).toContainText("Not saved");
    await changeQuality(frigateApp, walk, "sub");
    await expect(walk.stranger).toHaveAttribute("aria-pressed", "true");
    await expect(walk.card).toContainText("Not saved");

    await walk.card.getByRole("button", { name: "Save" }).click();
    await expect(walk.stranger).toHaveAttribute("data-saved", "true");
    await changeQuality(frigateApp, walk, "main");
    await expect(walk.stranger).toHaveAttribute("aria-pressed", "true");
    await expect(walk.stranger).toHaveAttribute("data-saved", "true");
    expect(walk.requests).toHaveLength(1);

    // what they have done since follows with the next jump
    await frigateApp.page.keyboard.press("ArrowRight");
    await expect.poll(() => walk.requests.length).toBe(2);
    expect(walk.requests[1].id).toBe("1700000000.5-noticed");
  });

  test("has the same objects on a slow device", async ({ frigateApp }) => {
    test.skip(
      frigateApp.isMobile,
      "Phones have it in a menu that covers the picture",
    );
    const walk = await openRecording(frigateApp);
    await walk.chooseStranger();
    // so it's still looking at the former video when this one is there
    await walk.slowDown(1000);
    await changeQuality(frigateApp, walk, "sub");
    await changeQuality(frigateApp, walk, "main");

    await expect(walk.stranger).toHaveAttribute("aria-pressed", "true");
    await expect(walk.card).toContainText(/here for \d s/);
  });

  for (const isToldLate of [false, true]) {
    test(`is looked at if it stands still${isToldLate ? ", and the browser tells late that it has jumped" : ""}`, async ({
      frigateApp,
    }) => {
      const { page, isMobile } = frigateApp;
      test.skip(isMobile, "Phones have it in a menu that covers the picture");
      const walk = await openRecording(frigateApp, { worker: SLOW_TO_LOAD });
      await page.keyboard.press("Space");
      await expect.poll(() => walk.isPaused()).toBe(true);
      await walk.showControls();
      await buttonOf(frigateApp, "Quality").click();
      await page.getByRole("menuitemradio", { name: "Low" }).click();
      await expect.poll(() => walk.duration()).toBeGreaterThan(40);

      if (isToldLate) {
        await page.locator("video").evaluate(tellLateAboutJump);
      }

      await walk.finishLoading();
      await expect(walk.boxes).toHaveCount(2);
      await expect.poll(() => walk.distanceTo(walk.sam)).toBeLessThan(CLOSE);
    });
  }

  test("still has the chosen one after it took long to load", async ({
    frigateApp,
  }) => {
    const { page, isMobile } = frigateApp;
    test.skip(isMobile, "Phones have it in a menu that covers the picture");
    const walk = await openRecording(frigateApp);
    await walk.chooseStranger();
    await expect(walk.card).toContainText("Not saved");
    // so an answer comes when nothing is on screen anymore
    await walk.slowDown(300);
    const goOn = await holdSmallVideo(frigateApp);
    await buttonOf(frigateApp, "Quality").click();
    const left = page.locator("video").evaluate(countBoxesOnBlank);
    await page.getByRole("menuitemradio", { name: "Low" }).click();

    // nothing is on screen, which doesn't mean that somebody has left
    expect(await left).toBe(0);
    const texts = await walk.card.evaluate(async (card) => {
      const texts = new Set<string>();
      const start = performance.now();

      while (performance.now() - start < 2000) {
        texts.add(card.textContent!);
        await new Promise(requestAnimationFrame);
      }

      return [...texts].join();
    });
    expect(texts).not.toContain("Has left the picture");

    const names = page.evaluate(waitForNames);
    goOn();
    // everybody is still known, even before the next look
    expect(await names).toEqual(["Person", "Sam"]);
    await expect(walk.stranger).toHaveAttribute("aria-pressed", "true");
    await expect(walk.boxes).toHaveCount(2);
  });

  test("leaves the controls under the mouse while it loads", async ({
    frigateApp,
  }) => {
    const { page, isMobile } = frigateApp;
    test.skip(isMobile, "There's no mouse");
    const walk = await openRecording(frigateApp);
    await walk.showControls();
    const speed = page.getByRole("button", { name: /^[\d.]+x$/ });
    const { x, y } = (await speed.boundingBox())!;

    const goOn = await holdSmallVideo(frigateApp);
    await buttonOf(frigateApp, "Quality").click();
    await page.getByRole("menuitemradio", { name: "Low" }).click();
    const isEmpty = () =>
      page
        .locator("video")
        .evaluate((video: HTMLVideoElement) => video.readyState === 0);
    await expect.poll(isEmpty).toBe(true);

    await page.mouse.move(x + 5, y + 5);
    await page.mouse.move(x + 8, y + 8);
    await expect(speed).toBeVisible();
    await speed.click();
    await expect(
      page.getByRole("menuitemradio", { name: "2x", exact: true }),
    ).toBeVisible();
    await page.keyboard.press("Escape");

    goOn();
    await expect.poll(isEmpty).toBe(false);
    // and they still go when the mouse does
    await expect(speed).toBeVisible();
    await page.mouse.move(2, 2);
    await expect(speed).toBeHidden();
  });
});

test.describe("Saving someone from a recording @high @mobile", () => {
  test("adds everything that was seen of them", async ({ frigateApp }) => {
    const { keyboard } = frigateApp.page;
    const walk = await openRecording(frigateApp);
    await walk.chooseStranger();
    await expect(walk.card).toContainText("Not saved");
    await walk.card.getByRole("button", { name: "Save" }).click();

    await expect(walk.card.getByRole("link")).toHaveAttribute(
      "href",
      /\/explore\?event_id=1700000000\.5-noticed$/,
    );
    await expect(walk.stranger).toHaveAttribute("data-saved", "true");
    const [first] = walk.requests;
    expect(first.label).toBe("person");
    expect(first.id).toBeUndefined();

    for (const [time, score, ...box] of first.sightings) {
      expect(time - START).toBeGreaterThan(4);
      expect(time - START).toBeLessThan(40);
      expect(score).toBe(0.9);
      [0.8, 0.2, 0.9, 0.6].forEach((side, i) =>
        expect(Math.abs(box[i] - side)).toBeLessThan(CLOSE),
      );
    }

    // they stay for a while, which is only known once something else is on screen
    const [saved] = first.sightings.at(-1)!;
    await expect.poll(() => walk.second()).toBeGreaterThan(saved - START + 1);
    expect(walk.requests).toHaveLength(1);
    await keyboard.press("ArrowRight");
    await expect.poll(() => walk.requests.length).toBe(2);
    expect(walk.requests[1].id).toBe("1700000000.5-noticed");
    expect(walk.requests[1].sightings.length).toBeGreaterThan(
      first.sightings.length,
    );
  });

  test("doesn't add what somebody else did after a gap", async ({
    frigateApp,
  }) => {
    const walk = await openRecording(frigateApp, { gap: 60 });
    await walk.jumpTo(17);
    await walk.chooseStranger();
    await walk.card.getByRole("button", { name: "Save" }).click();
    await expect(walk.stranger).toHaveAttribute("data-saved", "true");

    await expect.poll(() => walk.second()).toBeGreaterThan(21);
    await expect(walk.boxes).toHaveCount(2);
    await expect(walk.boxes.and(frigateApp.page.locator("[data-saved=true]")))
      // nobody knows them, as a minute has passed
      .toHaveCount(0);
    expect(walk.requests).toHaveLength(2);
    const [last] = walk.requests[1].sightings.at(-1)!;
    expect(last - START).toBeLessThan(20.5);
  });

  for (const [status, message] of [
    [500, /couldn't be saved/],
    [404, /no recording of it anymore/],
  ] as const) {
    test.describe(`with status ${status}`, () => {
      test.use({ expectedErrors: [new RegExp(String(status))] });

      test("tells what went wrong", async ({ frigateApp }) => {
        const { page } = frigateApp;
        const walk = await openRecording(frigateApp);
        walk.saveStatus = status;
        await walk.chooseStranger();
        const save = walk.card.getByRole("button", { name: "Save" });
        await save.click();

        await expect(page.getByText(message)).toBeVisible();
        await expect(walk.card).toContainText("Not saved");
        await expect(save).toBeEnabled();
      });
    });
  }

  test("isn't for viewers", async ({ frigateApp }) => {
    const walk = await openRecording(frigateApp, { isViewer: true });
    await walk.chooseStranger();
    await expect(walk.card).toContainText("Not saved");
    await expect(
      walk.card.getByRole("button", { name: "Follow" }),
    ).toBeVisible();
    await expect(walk.card.getByRole("button", { name: "Save" })).toHaveCount(
      0,
    );
  });
});

test.describe("The buttons for objects in a recording @high @mobile", () => {
  test("remember that nobody wants boxes", async ({ frigateApp }) => {
    const walk = await openRecording(frigateApp);
    await expect(walk.boxes).toHaveCount(2);
    await walk.showControls();
    await buttonOf(frigateApp, HIDE_BOXES).click();
    await expect(walk.boxes).toHaveCount(0);
    await expect(buttonOf(frigateApp, SHOW_BOXES)).toHaveAttribute(
      "aria-pressed",
      "false",
    );

    const again = await openRecording(frigateApp);
    await again.showControls();
    await expect(buttonOf(frigateApp, SHOW_BOXES)).toBeVisible();
    await expect(again.boxes).toHaveCount(0);

    await buttonOf(frigateApp, SHOW_BOXES).click();
    await expect(again.boxes).toHaveCount(2);
  });

  test("let the view follow what moves", async ({ frigateApp }) => {
    const map = frigateApp.page.getByTestId("zoom-map");
    const walk = await openRecording(frigateApp);
    await expect(walk.sam).toBeVisible();
    // both of them wouldn't fit in a part of the picture
    await walk.leaveAlone();
    const widthOfSam = async () => (await walk.sam.boundingBox())?.width ?? 0;
    const before = await widthOfSam();
    await walk.showControls();
    await buttonOf(frigateApp, AUTO_ZOOM).click();
    await expect(map).toBeVisible();
    await expect.poll(widthOfSam).toBeGreaterThan(before * 1.4);
    await expect.poll(() => walk.distanceTo(walk.sam)).toBeLessThan(CLOSE);

    // nobody could see anything if the view turned that fast
    await walk.playAt(4);
    await expect(
      buttonOf(frigateApp, "Auto zoom waits for a speed of 2x or less"),
    ).toHaveAttribute("aria-pressed", "true");
    await expect(map).toBeHidden();
    await expect(walk.boxes).toHaveCount(1);
  });

  test("tell when this device can't keep up", async ({ frigateApp }) => {
    const walk = await openRecording(frigateApp);
    await expect(walk.boxes).toHaveCount(2);
    await walk.slowDown(500);
    await walk.showControls();
    await walk.playAt(4);
    await expect(buttonOf(frigateApp, TOO_FAST)).toBeVisible();
    await expect(walk.boxes).toHaveCount(0);

    await walk.playAt(1);
    await expect(buttonOf(frigateApp, HIDE_BOXES)).toBeVisible();
    await expect(walk.boxes).toHaveCount(2);
  });

  test("come back as soon as somebody stops what was too fast", async ({
    frigateApp,
  }) => {
    const walk = await openRecording(frigateApp);
    await expect(walk.boxes).toHaveCount(2);
    await walk.slowDown(75);
    await walk.showControls();
    await walk.playAt(4);
    await expect(buttonOf(frigateApp, TOO_FAST)).toBeVisible();
    await expect(walk.boxes).toHaveCount(0);

    // whoever has left just before that isn't there anymore
    await walk.leaveAlone();
    await buttonOf(frigateApp, "Pause").click();
    await expect(buttonOf(frigateApp, HIDE_BOXES)).toBeVisible();
    await expect(walk.boxes).toHaveCount(1);
    await expect.poll(() => walk.distanceTo(walk.sam)).toBeLessThan(CLOSE);

    // that it's too fast is known without another look
    await walk.slowDown(15_000);
    await buttonOf(frigateApp, "Play").click();
    await expect(buttonOf(frigateApp, TOO_FAST)).toBeVisible();
    await expect(walk.boxes).toHaveCount(0);
  });

  test("fit on the smallest phones", async ({ frigateApp }) => {
    const { page, isMobile } = frigateApp;
    test.skip(!isMobile, "There's always more room on a desktop");
    await page.setViewportSize({ width: 320, height: 568 });
    const walk = await openRecording(frigateApp);
    await walk.showControls();

    for (const name of [HIDE_BOXES, AUTO_ZOOM]) {
      await expect(buttonOf(frigateApp, name)).toBeInViewport({ ratio: 1 });
    }

    // the bar that all of them are in
    const bar = buttonOf(frigateApp, "1x").locator("..");
    await expect(bar).toBeInViewport({ ratio: 1 });
  });

  test("aren't there if the server has no model", async ({ frigateApp }) => {
    const walk = await openRecording(frigateApp, { models: null });
    await walk.showControls();
    await expect(buttonOf(frigateApp, AUTO_ZOOM)).toHaveCount(0);
    await expect(buttonOf(frigateApp, HIDE_BOXES)).toHaveCount(0);
  });

  test("tell if this device can't do it at all", async ({ frigateApp }) => {
    const walk = await openRecording(frigateApp, { worker: BROKEN_WORKER });
    await walk.showControls();
    const buttons = buttonOf(
      frigateApp,
      "This browser couldn't run the detection.",
    );
    await expect(buttons).toHaveCount(2);
    await expect(buttons.first()).toBeDisabled();
  });
});

/** Someone who walks to the right for 25 seconds, starting at some time. */
function walkerFrom(start: number, time: number): Box {
  const left = 0.05 + 0.035 * (time - start);
  return [left, 0.3, left + 0.05, 0.6];
}

/** @param delay How much later than the recording the server's clock is */
function savedWalk(
  id: string,
  start: number,
  delay: number,
  more: Partial<SavedObject> = {},
): SavedObject {
  return {
    id,
    label: "person",
    name: null,
    start_time: start + delay,
    end_time: start + 25 + delay,
    path: Array.from({ length: 26 }, (_, i) => {
      const [left, , right, bottom] = walkerFrom(start, start + i);
      return [start + i + delay, (left + right) / 2, bottom];
    }),
    found_by: null,
    unusual: null,
    ...more,
  };
}

function onScreen(id: number, box: Box): TrackedObject {
  return {
    ...{ id, box, label: "person", score: 0.9, since: 0, restingSince: 0 },
    ...{ isStill: false, hasMoved: true, presence: 1 },
    ...{ eventId: null, isBacked: false, eventName: null, name: null },
    boxId: id,
  };
}

/** Which saved ones they are after somebody has watched them for some seconds. */
function identified(
  saved: SavedObject[],
  objects: (time: number) => TrackedObject[],
  from: number,
  to: number,
) {
  const identifier = new Identifier();
  identifier.setSaved(saved);
  let last: ReadonlyMap<number, SavedObject> = new Map();

  for (let time = from; time <= to; time += 0.1) {
    last = identifier.identify(objects(time), time);
  }

  return Object.fromEntries([...last].map(([id, object]) => [id, object.id]));
}

test.describe("Telling which saved objects they are @high @mobile", () => {
  test("finds out how far the clocks are apart", () => {
    // where one of them is, the other one comes by two seconds later
    const objects = (time: number) => [
      onScreen(1, walkerFrom(100, time)),
      onScreen(2, walkerFrom(102, time)),
    ];

    for (const delay of [-2, 0, 2]) {
      const saved = [
        savedWalk("first", 100, delay),
        savedWalk("second", 102, delay),
      ];
      expect(identified(saved, objects, 104, 108)).toEqual({
        1: "first",
        2: "second",
      });
    }
  });

  test("knows that nobody is two people", () => {
    const objects = (time: number) => {
      const [left, top, right, bottom] = walkerFrom(100, time);
      return [
        onScreen(1, [left - 0.03, top, right - 0.03, bottom]),
        onScreen(2, [left, top, right, bottom]),
      ];
    };
    const saved = [savedWalk("one", 100, 0)];
    expect(identified(saved, objects, 104, 108)).toEqual({ 2: "one" });
  });

  test("goes on when the server has lost them", () => {
    const lost = savedWalk("lost", 100, 0, { end_time: 106 });
    const objects = (time: number) => [onScreen(1, walkerFrom(100, time))];
    expect(identified([lost], objects, 104, 120)).toEqual({ 1: "lost" });
  });

  test("knows that what was found in the recording has no delay", () => {
    const objects = (time: number) => [
      onScreen(1, walkerFrom(100, time)),
      onScreen(2, walkerFrom(102, time)),
    ];
    const saved = [
      savedWalk("live", 100, 2),
      savedWalk("noticed", 102, 0, { found_by: "second_look" }),
    ];
    expect(identified(saved, objects, 104, 108)).toEqual({
      1: "live",
      2: "noticed",
    });
  });
});

test.describe("A picture that stands still @high @mobile", () => {
  test("only keeps the boxes that belong to something else", () => {
    const clock = { time: 0, pace: 1, now: () => clock.time };
    const limits = { minScore: 0.5, threshold: 0.7 };
    const tracker = new ObjectTracker(() => limits, clock);
    const whole: Box = [0.3, 0.2, 0.4, 0.6];
    const part: Box = [0.31, 0.2, 0.39, 0.32];
    const other: Box = [0.7, 0.2, 0.8, 0.6];
    const find = (...boxes: Box[]) =>
      boxes.map((box) => ({ label: "person", score: 0.9, box }));

    for (; clock.time < 500; clock.time += 100) {
      tracker.update(find(whole, part, other), clock.time);
    }

    // the last look before the pause misses two of them
    tracker.update(find(whole), clock.time);
    expect(tracker.at()).toHaveLength(3);

    clock.pace = 0;
    const left = tracker.at().map(({ box }) => box[0]);
    expect(left).toEqual([expect.closeTo(0.3), expect.closeTo(0.7)]);
    expect(tracker.at().map(({ presence }) => presence)).toEqual([1, 1]);
  });
});
