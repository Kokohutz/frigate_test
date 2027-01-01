/**
 * Pictures that are shown larger than they are, which viewing devices draw sharper.
 *
 * The browser of the tests has no GPU, but can pretend to have one. That's slow, so the
 * page is told to take it for a much faster one.
 */
import {
  test as base,
  expect,
  type FrigateApp,
} from "../fixtures/frigate-test";
import { dragOn } from "../helpers/drag";
import { openLivePicture } from "../helpers/live-picture";
import { openRecording } from "../helpers/recording";
import { installSmoothVideo, smoothWorker } from "../helpers/smooth-video";
import { zoomInOn } from "../helpers/zoom";
import type { Place } from "../../src/lib/paths/way";
import { Pace, type Way, type Work } from "../../src/lib/sharp-zoom/pace";

const test = base.extend<object, object>({
  launchOptions: [
    async ({ launchOptions }, use) => {
      await use({
        ...launchOptions,
        args: [
          ...(launchOptions.args ?? []),
          "--use-angle=swiftshader",
          "--enable-unsafe-swiftshader",
          "--ignore-gpu-blocklist",
        ],
      });
    },
    { scope: "worker" },
  ],
});

/** How many times faster a real GPU would be. */
const FAST = 1000;
const TOO_SLOW = 0.001;

/** Where somebody stands in the recording, and never moves. */
const STRANGER: Place = [0.85, 0.4];

const layerOf = ({ page }: FrigateApp) => page.getByTestId("sharp-zoom");
const mapOf = ({ page }: FrigateApp) => page.getByTestId("zoom-map");
const switchOf = ({ page }: FrigateApp) =>
  page.getByRole("button", { name: "Sharper" });

function pretendGpu({ page }: FrigateApp, speed: number) {
  return page.addInitScript((speed) => {
    localStorage.setItem("sharp-zoom-software-gpu", String(speed));
  }, speed);
}

/** @returns Waits until the page has given a GPU back */
async function watchGpu({ page }: FrigateApp): Promise<() => Promise<void>> {
  await page.addInitScript(() => {
    const { getContext } = HTMLCanvasElement.prototype;
    HTMLCanvasElement.prototype.getContext = function (
      this: HTMLCanvasElement,
      ...wanted: Parameters<typeof getContext>
    ) {
      this.addEventListener("webglcontextlost", () => {
        document.documentElement.dataset.gpu = "returned";
      });
      return getContext.apply(this, wanted);
    } as typeof getContext;
  });
  return () =>
    expect(page.locator("html")).toHaveAttribute("data-gpu", "returned");
}

/** Stop a recording, so that it always shows the same, and move in on somebody. */
async function moveInOnPaused(app: FrigateApp) {
  const walk = await openRecording(app);
  await app.page.keyboard.press("Space");
  await expect.poll(() => walk.isPaused()).toBe(true);
  await zoomInOn(app, app.page.locator("video"), STRANGER);
  await expect(mapOf(app)).toBeVisible();
}

/**
 * Play a recording that is made smooth.
 *
 * @param painter What the stand-in for the worker shows instead of the video
 */
async function openSmoothRecording(app: FrigateApp, painter?: string) {
  const walk = await openRecording(app, {
    settings: { smooth_video: { enabled: true, by_default: true } },
    mock: (page) => installSmoothVideo(page, smoothWorker(painter)),
  });
  await expect(app.page.getByTestId("smooth-video")).toBeVisible();
  return walk;
}

/**
 * Compare what's on screen with the layer, and without it.
 *
 * @param bottom Only the picture down to there, as a share of its height
 * @returns How much both differ at most, how much brighter it is with the layer, both from
 *   0 to 255, how many times steeper its steepest edge is, and by how many pixels of the
 *   screen everything has moved
 */
async function compare(app: FrigateApp, bottom = 1) {
  const { page } = app;
  const layer = layerOf(app);
  const box = (await layer.boundingBox())!;
  const clip = { ...box, height: box.height * bottom };
  const shoot = async () =>
    (await page.screenshot({ clip })).toString("base64");
  const setOpacity = (opacity: string) =>
    layer.evaluate((layer, opacity) => {
      layer.style.opacity = opacity;
    }, opacity);

  const sharp = await shoot();
  await setOpacity("0");
  const plain = await shoot();
  await setOpacity("");

  return page.evaluate(
    async (pictures) => {
      const [sharp, plain] = await Promise.all(
        pictures.map(async (picture) => {
          const file = await fetch(`data:image/png;base64,${picture}`);
          const image = await createImageBitmap(await file.blob());
          const { width, height } = image;
          const canvas = new OffscreenCanvas(width, height);
          const context = canvas.getContext("2d")!;
          context.drawImage(image, 0, 0);
          return context.getImageData(0, 0, width, height);
        }),
      );
      const steepest = ({ data, width }: ImageData) =>
        data.reduce(
          (most, value, i) =>
            i % 4 === 1 && i % (4 * width) > 4
              ? Math.max(most, Math.abs(value - data[i - 4]))
              : most,
          1,
        );
      const sum = ({ data }: ImageData) =>
        data.reduce((sum, value) => sum + value, 0);

      /** How well both match if one of them is moved. */
      const MAX_MOVE = 4;
      const mismatch = (right: number, down: number) => {
        const { width, height } = plain;
        let sum = 0;

        for (let y = MAX_MOVE; y < height - MAX_MOVE; y++) {
          for (let x = MAX_MOVE; x < width - MAX_MOVE; x++) {
            const from = 4 * (y * width + x) + 1;
            const to = from + 4 * (down * width + right);
            sum += Math.abs(sharp.data[to] - plain.data[from]);
          }
        }

        return sum;
      };
      const moves = Array.from(
        { length: 2 * MAX_MOVE + 1 },
        (_, i) => i - MAX_MOVE,
      );
      const bestOf = (mismatches: number[]) => {
        const least = Math.min(...mismatches);
        // along an edge, they match everywhere
        return mismatches[MAX_MOVE] > 1.2 * least
          ? moves[mismatches.indexOf(least)]
          : 0;
      };

      return {
        most: sharp.data.reduce(
          (most, value, i) => Math.max(most, Math.abs(value - plain.data[i])),
          0,
        ),
        brighter: (sum(sharp) - sum(plain)) / (sharp.data.length * 0.75),
        steeper: steepest(sharp) / steepest(plain),
        moved: [
          bestOf(moves.map((move) => mismatch(move, 0))),
          bestOf(moves.map((move) => mismatch(0, move))),
        ],
      };
    },
    [sharp, plain],
  );
}

test.describe("Enlarged pictures @high @mobile", () => {
  test("have sharper edges, and otherwise look the same", async ({
    frigateApp,
  }) => {
    const { page } = frigateApp;
    await pretendGpu(frigateApp, FAST);

    if (!frigateApp.isMobile) {
      // a pretended GPU takes long for large pictures. The width is odd, so what's in
      // the middle is between two pixels
      await page.setViewportSize({ width: 1023, height: 640 });
    }

    await openLivePicture(frigateApp);
    const player = page.locator("#player-container");
    // the picture is larger than a phone
    await zoomInOn(frigateApp, player, [0.5, 0.5]);
    await zoomInOn(frigateApp, player, [0.5, 0.5]);
    await expect(layerOf(frigateApp)).toBeVisible();
    await expect(switchOf(frigateApp)).toHaveAttribute("aria-pressed", "true");

    /** The view rolls out a little. */
    const expectRight = async () => {
      await expect(async () => {
        // without the small map, which lies on the picture
        const { brighter, steeper, moved } = await compare(frigateApp, 0.6);
        expect(moved).toEqual([0, 0]);
        expect(Math.abs(brighter)).toBeLessThan(0.3);
        expect(steeper).toBeGreaterThan(1.1);
      }).toPass();
      const layer = (await layerOf(frigateApp).boundingBox())!;
      const view = (await page
        .locator(".react-transform-wrapper")
        .boundingBox())!;

      for (const side of ["x", "y", "width", "height"] as const) {
        expect(Math.abs(layer[side] - view[side])).toBeLessThan(1.5);
      }
    };
    await expectRight();

    await dragOn(frigateApp, player, [0.6, 0.6], [0.45, 0.5]);
    await expectRight();
  });

  test("keep the round corners of their player", async ({ frigateApp }) => {
    await pretendGpu(frigateApp, FAST);
    await moveInOnPaused(frigateApp);
    await expect(layerOf(frigateApp)).toBeVisible();
    await expect(async () => {
      const { most, moved } = await compare(frigateApp);
      expect(moved).toEqual([0, 0]);
      expect(most).toBeLessThan(60);
      // there is something, though
      expect(most).toBeGreaterThan(5);
    }).toPass();
  });

  test("also show the pictures in between, while a video is made smooth", async ({
    frigateApp,
  }) => {
    const { page } = frigateApp;
    await pretendGpu(frigateApp, FAST);
    const walk = await openSmoothRecording(frigateApp);
    await zoomInOn(frigateApp, page.locator("video"), STRANGER);
    await expect(layerOf(frigateApp)).toBeVisible();

    await expect(async () => {
      // without the small map, which lies on the picture
      const { brighter, moved } = await compare(frigateApp, 0.6);
      expect(moved).toEqual([0, 0]);
      expect(Math.abs(brighter)).toBeLessThan(1);
    }).toPass();

    // it isn't only what lies below
    const smooth = page.getByTestId("smooth-video");
    await smooth.evaluate((canvas) => {
      canvas.style.opacity = "0";
    });
    expect((await compare(frigateApp, 0.6)).brighter).toBeLessThan(-20);

    // whoever stops the video sees what the camera has sent
    await page.keyboard.press("Space");
    await expect.poll(() => walk.isPaused()).toBe(true);
    await expect(smooth).toBeHidden();
    await expect(async () => {
      const { most } = await compare(frigateApp);
      expect(most).toBeLessThan(60);
    }).toPass();
  });

  test("never cover what they can't read", async ({ frigateApp }) => {
    await pretendGpu(frigateApp, FAST);
    await openSmoothRecording(frigateApp, "");
    await zoomInOn(frigateApp, frigateApp.page.locator("video"), STRANGER);
    await expect(layerOf(frigateApp)).toBeVisible();
    await expect(async () => {
      const { brighter } = await compare(frigateApp, 0.6);
      expect(Math.abs(brighter)).toBeLessThan(1);
    }).toPass();
  });

  test("stay as they are if somebody wants that", async ({ frigateApp }) => {
    await pretendGpu(frigateApp, FAST);
    await moveInOnPaused(frigateApp);
    await expect(layerOf(frigateApp)).toBeVisible();
    await switchOf(frigateApp).click();
    await expect(layerOf(frigateApp)).toHaveCount(0);
    await expect(switchOf(frigateApp)).toHaveAttribute("aria-pressed", "false");

    // also the next time
    await frigateApp.page.goto("about:blank");
    await moveInOnPaused(frigateApp);
    await expect(switchOf(frigateApp)).toHaveAttribute("aria-pressed", "false");
    await expect(layerOf(frigateApp)).toHaveCount(0);
    await switchOf(frigateApp).click();
    await expect(layerOf(frigateApp)).toBeVisible();
  });

  test("stay as they are on a device without a GPU", async ({ frigateApp }) => {
    const hasGivenUp = await watchGpu(frigateApp);
    await moveInOnPaused(frigateApp);
    await hasGivenUp();
    await expect(layerOf(frigateApp)).toHaveCount(0);
    // there's nothing to switch
    await expect(switchOf(frigateApp)).toHaveCount(0);
  });

  test("stay as they are if the GPU is too slow", async ({ frigateApp }) => {
    await pretendGpu(frigateApp, TOO_SLOW);
    await openRecording(frigateApp);
    await zoomInOn(frigateApp, frigateApp.page.locator("video"), STRANGER);
    // it has to try that first
    await expect(layerOf(frigateApp)).toBeAttached();
    await expect(layerOf(frigateApp)).toBeHidden();
    await expect(mapOf(frigateApp)).toBeVisible();
    await expect(switchOf(frigateApp)).toHaveCount(0);
  });
});

test.describe("How much a device can do for each picture", () => {
  const MINUTE = 60_000;
  /** Half of that may be used. */
  const INTERVAL = 66;
  const work: Work = { pixels: 100_000, drawnPixels: 1_000_000 };

  const chooseAt = (pace: Pace, now: number, interval = INTERVAL) =>
    pace.choose(work, interval, false, now);

  const note = (pace: Pace, way: Way, ...times: number[]) =>
    times.forEach((time) => pace.note(way, work, time));

  test("is found out by doing it a few times", () => {
    const pace = new Pace();
    const choose = () => chooseAt(pace, 0);
    expect(choose()).toBe("smart");
    note(pace, "smart", 90, 90, 90, 90);
    expect(choose()).toBe("smart");
    note(pace, "smart", 90);
    expect(choose()).toBe("simple");
    note(pace, "simple", 40, 40, 40, 40, 40);
    expect(choose()).toBeNull();
  });

  test("goes by the fastest, as the GPU may have been busy otherwise", () => {
    const pace = new Pace();
    note(pace, "smart", 90, 90, 20, 90, 90, 90);
    expect(chooseAt(pace, 0)).toBe("smart");
    // that was too long ago
    note(pace, "smart", 90, 90, 90, 90, 90, 90, 90);
    expect(chooseAt(pace, 0)).toBe("simple");
  });

  test("depends on how much there is to do, and on the time for it", () => {
    const pace = new Pace();
    note(pace, "smart", 40, 40, 40, 40, 40);
    expect(chooseAt(pace, 0)).toBe("simple");
    // the network only works on those pixels of the picture that are in view
    const closer = { ...work, pixels: 50_000 };
    expect(pace.choose(closer, INTERVAL, false, 0)).toBe("smart");
    expect(chooseAt(pace, 0, 250)).toBe("smart");
  });

  test("is less while the GPU also makes the video smooth", () => {
    const pace = new Pace();
    note(pace, "smart", 20, 20, 20, 20, 20);
    expect(pace.choose(work, INTERVAL, false, 0)).toBe("smart");
    expect(pace.choose(work, INTERVAL, true, 0)).toBe("simple");
    note(pace, "simple", 20, 20, 20, 20, 20);
    expect(pace.choose(work, INTERVAL, true, 0)).toBeNull();
  });

  test("is found out again later, less and less often", () => {
    const pace = new Pace();
    const choose = (minute: number) => chooseAt(pace, minute * MINUTE);
    const beSlow = () => note(pace, "smart", 40, 40, 40, 40, 40);
    beSlow();
    expect(choose(0)).toBe("simple");
    expect(choose(0.9)).toBe("simple");
    expect(choose(1)).toBe("smart");
    beSlow();
    expect(choose(1.1)).toBe("simple");
    expect(choose(2.9)).toBe("simple");
    expect(choose(3.1)).toBe("smart");
  });
});
