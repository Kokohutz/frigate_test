/**
 * Detection on the device that shows the page.
 *
 * What the models find depends on the hardware, so a stand-in takes the place of the
 * worker that runs them, and another one that of the server. This covers everything
 * in between, and the logic that works with what was found.
 */
import type { Page, WebSocketRoute } from "@playwright/test";
import { test, expect, type FrigateApp } from "../fixtures/frigate-test";
import { viewerProfile } from "../fixtures/mock-data/profile";
import type { Box, Detection } from "../../src/lib/browser-detection/boxes";
import {
  decodeQuantizedAnchors,
  decodeQueries,
  makeAnchors,
} from "../../src/lib/browser-detection/decode";
import { createObjectFilter } from "../../src/lib/browser-detection/filter";
import {
  chooseSizes,
  roomFor,
  withoutBorder,
} from "../../src/lib/browser-detection/sizes";
import { ObjectTracker } from "../../src/lib/browser-detection/tracker";
import type { CameraConfig } from "../../src/types/frigateConfig";

const TENSOR = { shape_offset: 0, scale: 1, zero: 0 };
const MODELS = {
  gpu: {
    id: "gpu-model",
    file: "gpu.onnx",
    half_file: "gpu-half.onnx",
    size: 640,
    labels: { 0: "person" },
    check: {},
  },
  cpu: {
    id: "cpu-model",
    file: "cpu.tflite",
    input: TENSOR,
    boxes: TENSOR,
    scores: TENSOR,
    classes: 91,
    labels: { 0: "person" },
  },
};

const WORKER = `
  self.onmessage = ({ data }) => {
    if (data.type === "load") {
      const device =
        data.device === "gpu"
          ? { kind: "gpu", vendor: "apple", half: true }
          : { kind: "cpu", vendor: null, half: false };
      self.postMessage({ type: "loaded", device });
    } else {
      const detections = [
        { label: "person", score: 0.912345, box: [0.1, 0.2, 0.3, 0.6] },
      ];
      self.postMessage({ type: "detected", id: data.id, detections, runTime: 8 });
    }
  };
`;
const BROKEN_WORKER = `
  self.onmessage = () =>
    self.postMessage({ type: "load-failed", failure: "load", message: "No model" });
`;

type Message = { type: string; id?: number; [key: string]: unknown };

/** Plays frigate/browser_detection/hub.py. */
class FakeHub {
  messages: Message[] = [];
  connections = 0;
  isConnected = false;
  private socket: WebSocketRoute | null = null;

  async install(page: Page) {
    await page.routeWebSocket("**/api/browser_detection/work", (socket) => {
      this.connections++;
      this.isConnected = true;
      this.socket = socket;
      socket.onMessage((text) => {
        this.messages.push(JSON.parse(text.toString()));
      });
      socket.onClose((code, reason) => {
        this.isConnected = false;
        void socket.close({ code, reason });
      });
    });
  }

  /** Ask for a look at a picture, which the stand-in doesn't even open. */
  ask(id: number, milliseconds = 60_000) {
    const header = Buffer.alloc(8);
    header.writeUInt32LE(id, 0);
    header.writeUInt16LE(milliseconds, 4);
    header.writeUInt8(102, 6);
    this.socket!.send(Buffer.concat([header, Buffer.from("a picture")]));
  }

  hangUp() {
    this.isConnected = false;
    return this.socket!.close({ code: 1012 });
  }

  answerTo(id: number) {
    return this.messages.find((message) => message.id === id);
  }
}

type Setup = {
  config?: { enabled: boolean; save: boolean };
  isViewer?: boolean;
  models?: typeof MODELS | null;
  worker?: string;
};

async function openPage(
  app: FrigateApp,
  path: string,
  {
    config = { enabled: true, save: true },
    isViewer = false,
    models = MODELS,
    worker = WORKER,
  }: Setup = {},
) {
  const { page } = app;
  const hub = new FakeHub();
  await app.installDefaults({
    config: { browser_detection: config },
    ...(isViewer ? { profile: viewerProfile() } : {}),
  });
  await hub.install(page);
  await page.route("**/api/browser_detection/models", (route) =>
    models ? route.fulfill({ json: models }) : route.fulfill({ status: 404 }),
  );
  await page.route("**/assets/detection.worker*.js", (route) =>
    route.fulfill({ contentType: "text/javascript", body: worker }),
  );
  await page.addInitScript(() => {
    // not every browser that runs the tests has it
    Object.defineProperty(navigator, "gpu", { value: {} });
  });
  await app.goto(path);
  return hub;
}

function chipOf(page: Page) {
  return page.getByTestId("device-detection-chip").first();
}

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
    await expect(details).toBeInViewport({ ratio: 1 });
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
      route.fulfill({ contentType: "text/javascript", body: WORKER }),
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
        { id: "car-1", label: "car", box: at(0.1) },
        { id: "person-1", label: "person", box: at(0.11) },
      ],
      50,
    );
    tracker.update([person(at(0.1), 0.6)], 200);

    // that also makes it certain
    expect(tracker.at(200).map(({ eventId }) => eventId)).toEqual(["person-1"]);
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
