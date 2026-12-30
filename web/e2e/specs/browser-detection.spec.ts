/**
 * Detection on the device that shows the page.
 *
 * What the models find depends on the hardware, so a stand-in takes the place of the
 * worker that runs them, and another one that of the server. This covers everything
 * in between, and the logic that works with what was found.
 */
import { test, expect } from "../fixtures/frigate-test";
import {
  BROKEN_WORKER,
  chipOf,
  openPage,
  type Setup,
  TENSOR,
  makeWorker,
} from "../helpers/device-detection";
import type { Box, Detection } from "../../src/lib/browser-detection/boxes";
import {
  CloseUpPlan,
  withCloseUps,
  type Coverage,
} from "../../src/lib/browser-detection/closeUps";
import {
  decodeQuantizedAnchors,
  decodeQueries,
  makeAnchors,
} from "../../src/lib/browser-detection/decode";
import { createObjectFilter } from "../../src/lib/browser-detection/filter";
import { differenceIn } from "../../src/lib/browser-detection/gpuInput";
import {
  conversionFor,
  scalePlanes,
  type Planes,
} from "../../src/lib/browser-detection/planes";
import {
  chooseSizes,
  roomFor,
  withoutBorder,
} from "../../src/lib/browser-detection/sizes";
import { ObjectTracker } from "../../src/lib/browser-detection/tracker";
import type { CameraConfig } from "../../src/types/frigateConfig";

test.describe("The worker that runs the models @high", () => {
  test("keeps its detector if the browser runs its file twice", async ({
    frigateApp,
  }) => {
    // As the parts that it loads import it, Safari runs it again, which must not
    // replace the one that has loaded the detector
    test.skip(frigateApp.isMobile, "nothing here depends on the size");
    const { page } = frigateApp;
    let url = "";
    await openPage(frigateApp, "/");
    page.on("request", (request) => {
      if (/detection\.worker[^/]*\.js$/.test(request.url())) {
        url ||= request.url();
      }
    });
    await page.reload();
    await expect.poll(() => url).not.toBe("");
    await page.unroute("**/assets/detection.worker*.js");

    const same = await page.evaluate(async (file) => {
      const code = `
        await import("${file}");
        const first = self.onmessage;
        await import("${file}?again");
        self.postMessage(typeof first === "function" && first === self.onmessage);`;
      const worker = new Worker(
        URL.createObjectURL(new Blob([code], { type: "text/javascript" })),
        { type: "module" },
      );

      return new Promise((resolve) => {
        worker.onmessage = ({ data }) => resolve(data);
        worker.onerror = () => resolve("failed");
      });
    }, url);

    expect(same).toBe(true);
  });
});

test.describe("Detection on this device @high @mobile", () => {
  test("looks at the server's pictures and tells how it's doing", async ({
    frigateApp,
  }) => {
    const { page, isMobile } = frigateApp;
    const hub = await openPage(frigateApp, "/");

    await expect
      .poll(() => hub.messages[0])
      .toMatchObject({
        type: "hello",
        kind: "gpu",
        vendor: "apple",
        // phones have a battery to care about
        share: isMobile ? 0.2 : 0.35,
      });

    hub.ask(7);
    await expect
      .poll(() => hub.answerTo(7))
      .toEqual({
        type: "found",
        id: 7,
        took: 8,
        objects: [["person", 0.9123, [0.1, 0.2, 0.3, 0.6]]],
      });

    // too late to be of use, but the server has to know that it's there
    hub.ask(8, 0);
    await expect
      .poll(() => hub.answerTo(8))
      .toEqual({ type: "found", id: 8, took: 0, objects: null });

    await chipOf(page).click();
    const details = page.getByRole("dialog");
    await expect(details).toContainText("Apple GPU");
    await expect(details).toContainText("1 picture");
    await expect(details).toContainText("8.0 ms");
    // half or more of its time is for other things
    await expect(details).toContainText(
      isMobile ? "62 looks a second" : "75 looks a second",
    );
    await expect(details).toBeInViewport({ ratio: 1 });
  });

  const LEVELS = {
    light: "light, finds",
    medium: "medium",
    strong: "strong, also",
    strongest: "the strongest",
  };

  for (const [text, [light, medium, strong, strongest], expected] of [
    [
      "a slow GPU gets the light model at once",
      [66, 110, 400, 900],
      ["light", "light"],
    ],
    [
      "a GPU that's in between keeps what it starts with",
      [42, 68, 240, 500],
      ["medium", "light"],
    ],
    [
      "a quick GPU gets a stronger model while it works",
      [9, 12, 30, 60],
      ["strong", "medium"],
    ],
    [
      "a very quick GPU gets the strongest one right away",
      [3, 6, 10, 18],
      ["strongest", "strongest"],
    ],
    [
      "a GPU that can't do as much as it seemed goes back",
      [9, 14, 200, 400],
      ["medium", "medium"],
    ],
  ] as const) {
    test(text, async ({ frigateApp }) => {
      const { page, isMobile } = frigateApp;
      const worker = makeWorker({
        "light.onnx": light,
        "medium.onnx": medium,
        "strong.onnx": strong,
        "strongest.onnx": strongest,
      });
      const hub = await openPage(frigateApp, "/", { worker });
      const details = page.getByRole("dialog");
      const level = LEVELS[expected[isMobile ? 1 : 0]];
      await expect.poll(() => hub.messages.length).toBeGreaterThan(0);

      // enough to be certain how quick it is, also after a change
      for (let id = 1; id <= 45; id++) {
        hub.ask(id);
        await expect.poll(() => hub.answerTo(id)).toBeDefined();
      }

      await chipOf(page).click();
      await expect(details).toContainText(level);

      // it's remembered
      await page.reload();
      await chipOf(page).click();
      await expect(details).toContainText(level);
    });
  }

  test("goes on with a lighter model after the page has crashed", async ({
    frigateApp,
  }) => {
    const { page, isMobile } = frigateApp;
    // what remains of a page that didn't get to say goodbye
    await page.addInitScript(() => {
      if (!sessionStorage.getItem("crashed")) {
        sessionStorage.setItem("crashed", "once");
        sessionStorage.setItem("gpu-running-detection", "yes");
      }
    });
    const hub = await openPage(frigateApp, "/");
    await expect.poll(() => hub.messages.length).toBeGreaterThan(0);
    const details = page.getByRole("dialog");
    await chipOf(page).click();
    // a phone has the lightest one already
    await expect(details).toContainText(isMobile ? "CPU" : LEVELS.light);
  });

  test("stops helping the server when that is turned off", async ({
    frigateApp,
  }) => {
    const { page } = frigateApp;
    const hub = await openPage(frigateApp, "/");
    await expect.poll(() => hub.isConnected).toBe(true);

    await chipOf(page).click();
    const help = page.getByRole("switch", { name: "Help the server" });
    await expect(help).toBeChecked();
    await help.click();

    await expect.poll(() => hub.isConnected).toBe(false);
    await expect(page.getByRole("dialog")).not.toContainText("For the server");

    await page.reload();
    await chipOf(page).click();
    await expect(help).not.toBeChecked();
    expect(hub.connections).toBe(1);

    await help.click();
    await expect.poll(() => hub.isConnected).toBe(true);
  });

  test("does nothing at all when it's turned off", async ({ frigateApp }) => {
    const { page } = frigateApp;
    const hub = await openPage(frigateApp, "/");
    await expect.poll(() => hub.isConnected).toBe(true);

    await chipOf(page).click();
    await page.getByRole("switch", { name: "Detect on this device" }).click();

    await expect.poll(() => hub.isConnected).toBe(false);
    await expect(
      page.getByRole("switch", { name: "Help the server" }),
    ).toHaveCount(0);
  });

  test("viewers aren't asked to help, as the pictures can be from any camera", async ({
    frigateApp,
  }) => {
    const { page } = frigateApp;
    const hub = await openPage(frigateApp, "/", { isViewer: true });

    await chipOf(page).click();
    await expect(
      page.getByRole("switch", { name: "Detect on this device" }),
    ).toBeChecked();
    await expect(
      page.getByRole("switch", { name: "Help the server" }),
    ).toHaveCount(0);
    expect(hub.connections).toBe(0);
  });

  test("connects again after the server was gone", async ({ frigateApp }) => {
    const hub = await openPage(frigateApp, "/");
    await expect.poll(() => hub.isConnected).toBe(true);

    await hub.hangUp();

    await expect
      .poll(() => hub.connections, { timeout: 15_000 })
      .toBeGreaterThan(1);
    hub.ask(9);
    await expect.poll(() => hub.answerTo(9)).toBeTruthy();
  });

  test("computers help on every page, phones only on the live page", async ({
    frigateApp,
  }) => {
    const { page, isMobile } = frigateApp;
    const hub = await openPage(frigateApp, "/export");
    await expect(page.getByText("Front Door - Person Alert")).toBeVisible();

    if (isMobile) {
      expect(hub.connections).toBe(0);
    } else {
      await expect.poll(() => hub.isConnected).toBe(true);
      await expect(chipOf(page)).toBeVisible();
    }
  });

  test("says what's wrong and can try again", async ({ frigateApp }) => {
    const { page } = frigateApp;
    const hub = await openPage(frigateApp, "/", { worker: BROKEN_WORKER });

    await chipOf(page).click();
    const details = page.getByRole("dialog");
    await expect(details).toContainText("This browser couldn't run");
    await expect(details).toContainText("No model");

    await page.route("**/assets/detection.worker*.js", (route) =>
      route.fulfill({ contentType: "text/javascript", body: makeWorker() }),
    );
    await details.getByRole("button", { name: "Try again" }).click();
    await expect(details).toContainText("Apple GPU");
    await expect.poll(() => hub.isConnected).toBe(true);
  });

  for (const [reason, setup] of [
    ["the server has no models", { models: null }],
    [
      "it's turned off for everybody",
      { config: { enabled: false, save: true } },
    ],
  ] as [string, Setup][]) {
    test(`isn't offered if ${reason}`, async ({ frigateApp }) => {
      const hub = await openPage(frigateApp, "/", setup);

      await expect(
        frigateApp.page.locator("[data-camera='front_door']").first(),
      ).toBeVisible();
      await expect(chipOf(frigateApp.page)).toHaveCount(0);
      expect(hub.connections).toBe(0);
    });
  }
});

const person = (box: Box, score = 0.9): Detection => ({
  label: "person",
  score,
  box,
});

test.describe("Sizes in which a CPU looks", () => {
  const camera = { width: 1920, height: 1080 };

  test("as thorough as the time allows", () => {
    expect(chooseSizes(camera, 0.0001, 100)).toEqual([
      { width: 960, height: 544 },
      { width: 480, height: 256 },
    ]);
    // even the slowest device looks at something
    expect(chooseSizes(camera, 1, 30)).toEqual([{ width: 320, height: 192 }]);
  });

  test("small pictures are looked at once and as they are", () => {
    const small = { width: 224, height: 160 };

    expect(chooseSizes(small, 0.0001, 100)).toEqual([small]);
  });

  test("small pictures share a few sizes", () => {
    expect(roomFor({ width: 96, height: 160 })).toEqual({
      width: 128,
      height: 192,
    });
    expect(roomFor({ width: 640, height: 352 })).toEqual({
      width: 640,
      height: 352,
    });
  });

  test("the border around a picture doesn't count", () => {
    const found = withoutBorder(
      [
        person([0.25, 0.25, 0.5, 0.5]),
        // reaches into the border on the right, and is only in the one below
        person([0.5, 0.1, 0.9, 0.2]),
        person([0.1, 0.8, 0.2, 0.9]),
      ],
      { width: 128, height: 192 },
      { width: 96, height: 128 },
    );

    expect(found.map(({ box }) => box.map((side) => +side.toFixed(3)))).toEqual(
      [
        [0.333, 0.375, 0.667, 0.75],
        [0.667, 0.15, 1, 0.3],
      ],
    );
  });
});

test.describe("Pictures from 4K cameras", () => {
  type Color = readonly [number, number, number];
  const ORANGE: Color = [230, 120, 20];
  const BLUE: Color = [40, 60, 200];
  const GRAY: Color = [128, 128, 128];
  const WHITE: Color = [255, 255, 255];
  const SIZE = { width: 64, height: 32 };

  /** What a video has in memory if each quarter of it has another color. */
  function makePlanes(
    [upperLeft, upperRight, lowerLeft, lowerRight]: readonly Color[],
    {
      matrix = "bt709",
      fullRange = false,
      isMixed = false,
    }: Partial<{
      matrix: "bt709" | "smpte170m";
      fullRange: boolean;
      isMixed: boolean;
    }> = {},
  ): Planes {
    const [width, height] = [256, 128];
    const [redShare, blueShare] =
      matrix === "bt709" ? [0.2126, 0.0722] : [0.299, 0.114];
    // cameras fill the rows up to a length that suits them
    const stride = width + 32;
    const start = stride * height;
    const step = isMixed ? 2 : 1;
    const colorSize = (stride / 2) * (height / 2);
    const data = new Uint8Array(start + 2 * colorSize).fill(77);
    const blue = { offset: start, stride: (stride / 2) * step };
    const red = { ...blue, offset: start + (isMixed ? 1 : colorSize) };

    for (let y = 0; y < height; y++) {
      for (let x = 0; x < width; x++) {
        const isRight = x >= width / 2;
        const [r, g, b] =
          y < height / 2
            ? isRight
              ? upperRight
              : upperLeft
            : isRight
              ? lowerRight
              : lowerLeft;
        const light =
          redShare * r + (1 - redShare - blueShare) * g + blueShare * b;
        const u = (b - light) / (2 - 2 * blueShare);
        const v = (r - light) / (2 - 2 * redShare);
        const place = (y >> 1) * blue.stride + (x >> 1) * step;
        data[y * stride + x] = Math.round(
          fullRange ? light : 16 + (light * 219) / 255,
        );
        data[blue.offset + place] = Math.round(
          128 + (fullRange ? u : (u * 224) / 255),
        );
        data[red.offset + place] = Math.round(
          128 + (fullRange ? v : (v * 224) / 255),
        );
      }
    }

    return {
      data,
      width,
      height,
      brightness: { offset: 0, stride },
      blue,
      red,
      colorStep: step,
      convert: conversionFor({ matrix, fullRange }, height),
    };
  }

  function colorAt(pixels: Int8Array, x: number, y: number, width: number) {
    const place = (y * width + x) * 3;
    return [...pixels.subarray(place, place + 3)].map((value) => value + 128);
  }

  function expectColor(color: number[], expected: Color) {
    color.forEach((value, i) =>
      expect(Math.abs(value - expected[i])).toBeLessThanOrEqual(3),
    );
  }

  for (const [kind, options] of [
    ["the usual ones", {}],
    ["those of old television", { matrix: "smpte170m" }],
    ["with the darkest and brightest values", { fullRange: true }],
    ["with red and blue in one place", { isMixed: true }],
  ] as const) {
    test(`keep their colors on the CPU, ${kind}`, () => {
      const planes = makePlanes([ORANGE, BLUE, GRAY, WHITE], options);
      const pixels = scalePlanes(planes, [0, 0, 1, 1], SIZE, SIZE);
      const at = (x: number, y: number) => colorAt(pixels, x, y, SIZE.width);

      expectColor(at(0, 0), ORANGE);
      expectColor(at(31, 15), ORANGE);
      expectColor(at(32, 0), BLUE);
      expectColor(at(0, 16), GRAY);
      expectColor(at(63, 31), WHITE);
    });
  }

  test("only the part that matters is scaled", () => {
    const planes = makePlanes([ORANGE, BLUE, GRAY, WHITE]);
    const room = { width: 96, height: 64 };
    // most of it is in the lower right quarter
    const pixels = scalePlanes(planes, [0.25, 0.25, 1, 1], SIZE, room);
    const at = (x: number, y: number) => colorAt(pixels, x, y, room.width);

    expectColor(at(20, 9), ORANGE);
    expectColor(at(22, 9), BLUE);
    expectColor(at(20, 11), GRAY);
    expectColor(at(63, 31), WHITE);
    // the rest of the input stays black
    expectColor(at(64, 31), [0, 0, 0]);
    expectColor(at(0, 32), [0, 0, 0]);
  });

  test("the GPU notices if it can't read them where they are", () => {
    const size = { width: 64, height: 48 };
    const room = { width: 64, height: 36 };
    const picture = (value: (x: number, y: number) => number) =>
      Float32Array.from({ length: size.width * size.height * 3 }, (_, i) => {
        const y = Math.floor(i / size.width) % size.height;
        return y < room.height ? value(i % size.width, y) : 0;
      });
    const stripes = (x: number, y: number) => ((x + y) % 16) / 16;
    const right = picture(stripes);
    const compare = (found: Float32Array, expected = right) =>
      differenceIn(found, expected, size, room);

    expect(compare(right)).toBe(0);
    // browsers may have slightly different ideas of colors
    expect(compare(picture((x, y) => stripes(x, y) * 0.96))).toBeLessThan(0.1);
    expect(compare(picture(() => 0))).toBeGreaterThan(0.5);
    expect(compare(picture((x, y) => stripes(x + 8, y)))).toBeGreaterThan(0.5);
    // a dark room doesn't tell anything
    expect(
      compare(
        right,
        picture(() => 0.01),
      ),
    ).toBeNull();
  });
});

test.describe("What the models put out", () => {
  test("the light model has as many anchors as on the server", () => {
    expect(makeAnchors(320, 320).length / 4).toBe(2034);
    expect(makeAnchors(192, 160).length / 4).toBe(
      12 * 10 * 3 + (6 * 5 + 3 * 3 + 2 * 2 + 1 + 1) * 6,
    );
  });

  test("the light model's boxes are relative to its anchors", () => {
    const anchors = new Float32Array([0.5, 0.5, 0.4, 0.2, 0.2, 0.2, 0.1, 0.1]);
    const found = decodeQuantizedAnchors(
      // the first is moved by a tenth of its size and twice as wide
      new Int8Array([0, 10, 0, 35, 0, 0, 0, 0]),
      new Int8Array([-100, 100, -90, 90, -100, -80]),
      {
        boxes: { ...TENSOR, scale: 0.1 },
        scores: { ...TENSOR, scale: 1 / 255, zero: -128 },
        classes: 3,
        labels: { 0: "person", 1: "car" },
      },
      anchors,
      0.5,
    );

    expect(found).toHaveLength(1);
    expect(found[0].label).toBe("person");
    expect(found[0].score).toBeCloseTo(228 / 255);
    const [left, top, right, bottom] = found[0].box;
    expect((left + right) / 2).toBeCloseTo(0.52);
    expect(right - left).toBeCloseTo(0.2 * Math.exp(0.7));
    expect([top, bottom]).toEqual([
      expect.closeTo(0.3, 5),
      expect.closeTo(0.7, 5),
    ]);
  });

  test("the thorough model names each object once", () => {
    const logit = (score: number) => Math.log(score ** 2 / (1 - score ** 2));
    const found = decodeQueries(
      new Float32Array([logit(0.8), -9, -9, logit(0.6), logit(0.3), -9]),
      new Float32Array([
        0.5, 0.5, 0.2, 0.4, 0.95, 0.5, 0.2, 0.2, 0.1, 0.1, 0.1, 0.1,
      ]),
      { 0: "person", 1: "car" },
      0.5,
    );

    expect(found.map(({ label, score }) => [label, +score.toFixed(2)])).toEqual(
      [
        ["person", 0.8],
        ["car", 0.6],
      ],
    );
    // it doesn't reach out of the picture
    expect(found[1].box[2]).toBe(1);
  });
});

test.describe("Close-ups", () => {
  const model = { width: 640, height: 384 };
  const planFor = (width: number, height: number) => {
    const tracker = new ObjectTracker(() => ({
      minScore: 0.5,
      threshold: 0.5,
    }));
    const plan = new CloseUpPlan(tracker, () => ({ width, height }));
    return { tracker, plan };
  };

  test("take turns with the quarters of a large picture", () => {
    const { plan } = planFor(1920, 1080);
    const areas = [1, 2, 3, 4].flatMap((time) => plan.choose(model, 1, time));

    expect(new Set(areas.map(String)).size).toBe(4);
    // together, they show all of it
    expect(Math.min(...areas.map(([left]) => left))).toBe(0);
    expect(Math.max(...areas.map(([, , right]) => right))).toBeCloseTo(1);
    // the one that has waited longest is next
    expect(plan.choose(model, 1, 5)).toEqual([areas[0]]);
  });

  test("are of smaller parts if the picture is huge", () => {
    expect(planFor(3840, 2160).plan.choose(model, 20)).toHaveLength(9);
  });

  test("don't happen if the model sees everything anyway", () => {
    const { plan } = planFor(640, 360);

    expect(plan.choose(model, 2)).toEqual([]);
    expect(plan.coverageOf([])).toBeNull();
  });

  test("are mostly of where somebody small is", () => {
    const { plan, tracker } = planFor(1920, 1080);
    const now = performance.now();
    tracker.update([person([0.1, 0.1, 0.12, 0.18])], now - 1);
    tracker.update([person([0.1, 0.1, 0.12, 0.18])], now);
    const areas = Array.from({ length: 20 }, (_, i) =>
      plan.choose(model, 1, i * 100),
    );
    const count = areas.filter(([[left, top]]) => left + top === 0).length;

    expect(count).toBeGreaterThan(8);
    expect(count).toBeLessThan(16);
  });

  test("decide about who's small, and don't add halves of somebody", () => {
    const area: Box = [0.5, 0, 1, 0.5];
    const near = person([0.1, 0.2, 0.3, 0.9]);
    const found = withCloseUps(
      [
        near,
        // only guesses, where the close-up knows better
        person([0.7, 0.1, 0.75, 0.2], 0.6),
        person([0.55, 0.1, 0.6, 0.2], 0.6),
        // nobody has looked there more closely
        person([0.1, 0.05, 0.12, 0.1], 0.7),
        person([0.2, 0.05, 0.22, 0.1], 0.4),
      ],
      [
        {
          area,
          detections: [
            person([0.8, 0.2, 0.85, 0.4], 0.8),
            // they stand on the border
            person([0, 0.5, 0.05, 0.7], 0.85),
            person([0.2, 0.8, 0.25, 1], 0.85),
          ],
        },
      ],
      { areas: [area], smallHeight: 0.15 },
    );

    expect(found.map(({ score }) => score)).toEqual([0.9, 0.8, 0.7]);
    expect(found[0]).toEqual(near);
    [0.9, 0.1, 0.925, 0.2].forEach((side, i) =>
      expect(found[1].box[i]).toBeCloseTo(side),
    );
  });
});

test.describe("Following objects", () => {
  const limits = () => ({ minScore: 0.5, threshold: 0.7 });
  const at = (x: number): Box => [x, 0.4, x + 0.1, 0.7];

  test("shows an object once it was found twice, and lets it glide", () => {
    const tracker = new ObjectTracker(limits);
    tracker.update([person(at(0.1))], 0);
    expect(tracker.at(10)).toEqual([]);

    for (let i = 1; i <= 10; i++) {
      tracker.update([person(at(0.1 + i * 0.02))], i * 200);
    }

    const [now] = tracker.at(2000);
    const [later] = tracker.at(2100);
    expect(now.label).toBe("person");
    expect(later.box[0]).toBeGreaterThan(now.box[0] + 0.005);
    expect(later.id).toBe(now.id);
  });

  test("shows what only the server finds where it says so", () => {
    const tracker = new ObjectTracker(limits, undefined, new Set(["fire"]));
    const fire = { id: "1.5-a", label: "fire", name: null, box: at(0.1) };
    const other = { ...fire, id: "1.5-b", label: "person" };
    tracker.noteServerObjects([fire, other], 0);
    const [shown, ...rest] = tracker.at(100);
    expect(shown).toMatchObject({ label: "fire", eventId: "1.5-a" });
    expect(rest).toEqual([]);
    // the server knows that already
    expect(tracker.found(100)).toEqual([]);

    tracker.noteServerObjects([{ ...fire, box: at(0.6) }], 500);
    expect(tracker.at(600)[0]).toMatchObject({ id: shown.id, hasMoved: true });
    // such a list may be older than the news
    tracker.noteServerObjects([other], 1000, true);
    expect(tracker.at(1100)).toHaveLength(1);
    tracker.noteServerObjects([other], 5000, true);
    expect(tracker.at(5100)).toEqual([]);

    tracker.noteServerObjects([fire], 6000);
    tracker.noteEnd(fire.id);
    expect(tracker.at(6100)).toEqual([]);
  });

  test("doesn't show what is only suspected", () => {
    const tracker = new ObjectTracker(limits);

    for (let i = 0; i < 10; i++) {
      tracker.update([person(at(0.1), 0.6)], i * 200);
    }

    expect(tracker.at(1800)).toEqual([]);
  });

  test("knows what the server follows as well", () => {
    const tracker = new ObjectTracker(limits);
    tracker.update([person(at(0.1), 0.6)], 0);
    tracker.noteServerObjects(
      [
        { id: "car-1", label: "car", name: null, box: at(0.1) },
        { id: "person-1", label: "person", name: "Sam", box: at(0.11) },
      ],
      50,
    );
    tracker.update([person(at(0.1), 0.6)], 200);

    // that also makes it certain
    expect(tracker.at(200)).toMatchObject([
      { eventId: "person-1", name: "Sam" },
    ]);
  });

  test("forgets what has left, but not at once", () => {
    const tracker = new ObjectTracker(limits);

    for (let i = 0; i < 5; i++) {
      tracker.update([person(at(0.1))], i * 200);
    }

    tracker.update([], 1000);
    expect(tracker.at(1000)).toHaveLength(1);
    tracker.update([], 2000);
    expect(tracker.at(2000)).toEqual([]);
  });

  test("waits for a close-up before it gives up on somebody small", () => {
    const tracker = new ObjectTracker(limits);
    const small: Box = [0.1, 0.1, 0.12, 0.18];
    const [here, elsewhere]: Coverage[] = [0, 0.4].map((start) => ({
      areas: [[start, start, start + 0.6, start + 0.6]],
      smallHeight: 0.15,
    }));

    for (let i = 0; i < 5; i++) {
      tracker.update([person(small)], i * 100, here);
    }

    // nobody would find them in the whole picture
    for (let i = 5; i < 10; i++) {
      tracker.update([], i * 100, elsewhere);
    }

    expect(tracker.at(900)).toMatchObject([{ presence: 1 }]);

    // now they really are gone
    for (let i = 10; i < 16; i++) {
      tracker.update([], i * 100, here);
    }

    expect(tracker.at(1500)).toEqual([]);
  });

  test("doesn't wait forever for a close-up", () => {
    const tracker = new ObjectTracker(limits);
    const coverage: Coverage = { areas: [], smallHeight: 0.5 };

    for (let i = 0; i < 30; i++) {
      tracker.update(i < 5 ? [person(at(0.1))] : [], i * 100, coverage);
    }

    expect(tracker.at(2900)).toEqual([]);
  });

  test("tells what has moved from what only trembles", () => {
    const tracker = new ObjectTracker(limits);

    for (let i = 0; i <= 20; i++) {
      tracker.update(
        [person(at(0.1 + i * 0.01)), person(at(0.8 + (i % 2) * 0.005))],
        i * 200,
      );
    }

    expect(tracker.at(4000).map(({ hasMoved }) => hasMoved)).toEqual([
      true,
      false,
    ]);
  });

  test("follows the camera's rules", () => {
    const filter = createObjectFilter({
      detect: { width: 1000, height: 500 },
      objects: {
        track: ["person"],
        mask: {
          grass: { enabled: true, coordinates: "0,0.8,0.5,0.8,0.5,1,0,1" },
        },
        filters: {
          person: {
            min_area: 2000,
            max_area: 100_000,
            min_ratio: 0,
            max_ratio: 100,
            min_score: 0.4,
            threshold: 0.6,
            mask: {},
          },
        },
      },
    } as unknown as CameraConfig);

    expect(filter.allows(person([0.6, 0.5, 0.7, 0.9]))).toBe(true);
    // stands on the grass, is too small, or isn't wanted
    expect(filter.allows(person([0.1, 0.5, 0.2, 0.9]))).toBe(false);
    expect(filter.allows(person([0.6, 0.5, 0.62, 0.55]))).toBe(false);
    expect(
      filter.allows({ ...person([0.6, 0.5, 0.7, 0.9]), label: "car" }),
    ).toBe(false);
    expect(filter.limitsOf("person")).toEqual({
      minScore: 0.4,
      threshold: expect.closeTo(0.55),
    });
  });
});
