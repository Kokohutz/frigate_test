/**
 * Noticing what somebody has left or taken: the rules for comparing pictures, and the
 * work that computers do with recordings.
 */
import { readFileSync } from "node:fs";
import type { Page } from "@playwright/test";
import { expect, test } from "../fixtures/frigate-test";
import { openPage, type Setup } from "../helpers/device-detection";
import { packWork, VIDEO, WorkServer } from "../helpers/server-work";
import {
  findChanged,
  findPlaces,
  findSquare,
  knownInBoth,
  type Place,
  type Planes,
  steady,
} from "../../src/lib/package-recognition/changes";
import { findCertainty } from "../../src/lib/package-recognition/judge";
import type { PackagePlace } from "../../src/lib/package-recognition/protocol";

type Sides = [number, number, number, number];
/** Something in a picture, with its color. */
type Thing = [...Sides, number, number, number];

/** The program at Modal has to do the same, see frigate/test/test_modal_packages.py. */
const CASES: {
  size: [width: number, height: number];
  height: number;
  cases: {
    why: string;
    before: Thing[];
    after: Thing[];
    /** What's only in the first two pictures of both sides. */
    passing?: Thing[];
    /** How much brighter it is afterwards. */
    light?: number;
    areas: Sides[];
    places: Place[];
  }[];
  squares: { place: Place; square: [number, number, number] }[];
  judged: { packages: number[]; others: number[]; certainty: number }[];
} = JSON.parse(readFileSync("../frigate/test/fixtures/packages.json", "utf-8"));

/** Draw the pictures from before or after a visit. */
function draw(things: Thing[], passing: Thing[], light: number): Planes[] {
  const [width, height] = CASES.size;
  return Array.from({ length: 5 }, (_, number) => {
    const all = (number < 2 ? [...things, ...passing] : [...things]).reverse();
    const data = new Float32Array(3 * width * height);

    for (let i = 0; i < data.length; i++) {
      const color = Math.floor(i / (width * height));
      const y = Math.floor(i / width) % height;
      const x = i % width;
      const thing = all.find(
        ([left, top, right, bottom]) =>
          x >= left && x < right && y >= top && y < bottom,
      );
      const value =
        thing?.[4 + color] ??
        110 + 40 * Math.sin(x * 0.11) * Math.sin(y * 0.13);
      data[i] = Math.floor(value * light + 0.5);
    }

    return { width, height, data };
  });
}

test.describe("Packages — the rules of comparing pictures @high @mobile", () => {
  for (const { why, areas, places, ...scene } of CASES.cases) {
    test(`finds the right places if ${why}`, () => {
      const { before, after, passing = [], light = 1 } = scene;
      const old = steady(draw(before, passing, 1));
      const recent = steady(draw(after, passing, light));
      const known = knownInBoth(old, recent);
      expect(
        findPlaces(
          findChanged(old, recent, known),
          known,
          CASES.size,
          areas,
          CASES.height,
        ),
      ).toEqual(places);
    });
  }

  test("cuts out the same squares, and is as certain", () => {
    for (const { place, square } of CASES.squares) {
      expect(findSquare(place)).toEqual(square);
    }

    for (const { packages, others, certainty } of CASES.judged) {
      expect(findCertainty(packages, others)).toBeCloseTo(certainty, 5);
    }
  });
});

/** Tells the average of each color, for pictures of 32 by 32 pixels. */
const COLORS_MODEL = Buffer.from(
  "CAgSADqCAQohCgZwaXhlbHMSBG1lYW4iEUdsb2JhbEF2ZXJhZ2VQb29sChgKBG1lYW4SB251bWJlcnMi" +
    "B0ZsYXR0ZW4SBmNvbG9yc1ogCgZwaXhlbHMSFgoUCAESEAoCCAEKAggDCgIIIAoCCCBiGQoHbnVtYmVy" +
    "cxIOCgwIARIICgIIAQoCCANCBAoAEBE=",
  "base64",
);
const word = (...numbers: number[]) =>
  Buffer.from(Int8Array.from(numbers)).toString("base64");

const KIND = "colors-1";
const MODEL = {
  kind: KIND,
  file: "pictures.onnx?v=1",
  side: 32,
  scale: 200,
  // brown is a package, and gray is not
  packages: {
    numbers: [word(100, 40, -30)],
    numbers_of_others: [word(-70, -70, -70)],
  },
};

/** Finds something that was left if the first picture is a good one. */
const COMPARER = `
  self.onmessage = ({ data: { number, request } }) => {
    const { model, baseUrl, visit } = request;
    const length = new DataView(visit).getUint32(0, true);
    const { id, before } = JSON.parse(
      new TextDecoder().decode(new Uint8Array(visit, 4, length)),
    );
    const isRight =
      model.kind === "${KIND}" && baseUrl.endsWith("/browser_models/");
    const box = [0.4, 0.5, 0.5, 0.6];
    self.postMessage(
      isRight
        ? {
            number,
            response: {
              places: before.length > 0
                ? [{ box, before: 0.01, after: 0.98 }]
                : null,
              runTime: id === "slow" ? 60_000 : 5,
            },
          }
        : { number, error: "Not what the server said" },
    );
  };
`;

/** See frigate/parcels/package.py. */
const packVisit = (
  id: string,
  before: Buffer[],
  after: Buffer[],
  video: object = VIDEO,
) =>
  packWork(
    {
      id,
      video,
      before: before.map(({ length }) => length),
      after: after.map(({ length }) => length),
      areas: [[0.1, 0.1, 0.9, 1]],
      height: 0.5,
    },
    [...before, ...after],
  );
const PICTURE = Buffer.from("a picture");
const VISIT = packVisit("any", [PICTURE], [PICTURE]);

type Options = Omit<Setup, "mock"> & {
  isEnabled?: boolean;
  /** Whether to use what really compares pictures, with a tiny model. */
  isReal?: boolean;
};

/** Open the app, whose server has visits to look at. */
async function openWith(
  frigateApp: Parameters<typeof openPage>[0],
  { isEnabled = true, isReal = false, ...setup }: Options = {},
) {
  type Answer = { models: string; places: PackagePlace[] | null };
  const work = new WorkServer<Answer>("packages/next", "packages/*/answer");
  const requests: string[] = [];
  const mock = async (page: Page) => {
    await work.install(page);
    await page.route("**/api/pictures/model", (route) => {
      requests.push("about the model");
      return route.fulfill({ json: MODEL });
    });
    await page.route("**/browser_models/pictures.onnx*", (route) => {
      requests.push("the model");
      return route.fulfill({
        contentType: "application/octet-stream",
        body: COLORS_MODEL,
      });
    });

    if (!isReal) {
      await page.route("**/assets/comparer.worker*.js", (route) =>
        route.fulfill({ contentType: "text/javascript", body: COMPARER }),
      );
    }
  };
  await openPage(frigateApp, "/", {
    config: { enabled: true, save: false },
    cameras: { front_door: { packages: { enabled: isEnabled } } },
    ...setup,
    mock,
  });
  return { work, requests };
}

/** Let the browser make a video picture of a gray floor, maybe with a brown box. */
async function film(page: Page, hasBox: boolean): Promise<Buffer> {
  const picture = await page.evaluate(async (hasBox) => {
    const canvas = new OffscreenCanvas(640, 360);
    const context = canvas.getContext("2d")!;
    context.fillStyle = "rgb(110 110 110)";
    context.fillRect(0, 0, 640, 360);

    if (hasBox) {
      context.fillStyle = "rgb(196 154 108)";
      context.fillRect(300, 200, 44, 40);
    }

    return new Promise<string>((resolve, reject) => {
      const encoder = new VideoEncoder({
        output: (chunk) => {
          const data = new Uint8Array(chunk.byteLength);
          chunk.copyTo(data);
          resolve(btoa(String.fromCharCode(...data)));
        },
        error: reject,
      });
      encoder.configure({
        codec: "vp8",
        width: 640,
        height: 360,
        bitrate: 4_000_000,
      });
      const frame = new VideoFrame(canvas, { timestamp: 0 });
      encoder.encode(frame, { keyFrame: true });
      frame.close();
      void encoder.flush();
    });
  }, hasBox);
  return Buffer.from(picture, "base64");
}

test.describe("Packages — computers compare recordings @high", () => {
  test.skip(
    ({ frigateApp }) => frigateApp.isMobile,
    "The model is too large for phones",
  );

  test("tells the server what has changed", async ({ frigateApp }) => {
    const { work, requests } = await openWith(frigateApp);
    await expect
      .poll(() => work.requests)
      .toEqual([{ page: expect.any(String), codecs: ["avc1"] }]);
    await work.next(packVisit("first", [PICTURE], [PICTURE]));
    await expect
      .poll(() => work.results)
      .toEqual([
        {
          id: "first",
          page: work.requests[0].page,
          models: KIND,
          places: [{ box: [0.4, 0.5, 0.5, 0.6], before: 0.01, after: 0.98 }],
        },
      ]);
    // it goes on, and also tells when it couldn't look
    await work.next(packVisit("broken", [], [PICTURE]));
    await expect.poll(() => work.results.at(1)?.places).toBeNull();
    expect(requests).toEqual(["about the model"]);
  });

  test("doesn't rest for minutes after one that took long", async ({
    frigateApp,
  }) => {
    const { work } = await openWith(frigateApp);
    await work.next(packVisit("slow", [PICTURE], [PICTURE]));
    await expect.poll(() => work.results).toHaveLength(1);
    const since = Date.now();
    await work.next(VISIT);
    await expect.poll(() => work.results, { timeout: 15_000 }).toHaveLength(2);
    expect(Date.now() - since).toBeGreaterThan(9_000);
  });

  test("looks at real video, and only gets the model if it's needed", async ({
    frigateApp,
  }) => {
    const { page } = frigateApp;
    const { work, requests } = await openWith(frigateApp, { isReal: true });
    const [empty, full] = [await film(page, false), await film(page, true)];
    const times = (picture: Buffer, count: number) =>
      Array.from({ length: count }, () => picture);
    // every browser that runs the tests can read this kind
    const video = { ...VIDEO, codec: "vp8", description: "" };
    const send = async (before: Buffer[], after: Buffer[]) => {
      const count = work.results.length;
      await work.next(packVisit("real", before, after, video));
      await expect.poll(() => work.results.length).toBe(count + 1);
      return work.results[count].places;
    };

    expect(await send(times(empty, 5), times(empty, 5))).toEqual([]);
    expect(await send(times(empty, 2), times(full, 5))).toBeNull();
    expect(requests).toEqual(["about the model"]);

    const left = (await send(times(empty, 4), times(full, 3)))!;
    expect(left).toHaveLength(1);
    const sides = [300 / 640, 200 / 360, 344 / 640, 240 / 360];
    sides.forEach((side, i) => expect(left[0].box[i]).toBeCloseTo(side, 1));
    expect(left[0].before).toBeLessThan(0.05);
    expect(left[0].after).toBeGreaterThan(0.95);
    expect(requests).toEqual(["about the model", "the model"]);

    const taken = (await send(times(full, 3), times(empty, 3)))!;
    expect(taken).toHaveLength(1);
    expect(taken[0].before).toBeGreaterThan(0.95);
    expect(taken[0].after).toBeLessThan(0.05);
    expect(requests).toHaveLength(2);
  });

  test("notices that the server has got another model", async ({
    frigateApp,
  }) => {
    const { work, requests } = await openWith(frigateApp);
    work.isTooLate = true;
    await work.next(VISIT);
    await expect.poll(() => work.results).toHaveLength(1);
    expect(requests).toHaveLength(1);
    await work.next(VISIT);
    await expect.poll(() => work.results).toHaveLength(2);
    expect(requests).toHaveLength(2);
  });

  test("says goodbye, so that the server doesn't wait for it", async ({
    frigateApp,
  }) => {
    const { page } = frigateApp;
    const goodbyes: { page: string }[] = [];
    const { work } = await openWith(frigateApp);
    await page.route("**/api/packages/leave", (route) => {
      expect(route.request().headers()["x-csrf-token"]).toBe("1");
      goodbyes.push(route.request().postDataJSON());
      return route.fulfill({ json: { success: true } });
    });
    await expect.poll(() => work.requests).toHaveLength(1);
    await page.evaluate(() => window.dispatchEvent(new Event("pagehide")));
    await expect
      .poll(() => goodbyes)
      .toEqual([{ page: work.requests[0].page }]);
  });
});

test.describe("Packages — who doesn't do it @high @mobile", () => {
  for (const [who, options, isOnPhone] of [
    ["viewers don't", { isViewer: true }, false],
    ["nobody does it while it's off", { isEnabled: false }, false],
    ["phones don't", {}, true],
  ] as [string, Options, boolean][]) {
    test(who, async ({ frigateApp }) => {
      test.skip(
        isOnPhone && !frigateApp.isMobile,
        "Computers do, see the tests above",
      );
      const { work } = await openWith(frigateApp, options);
      await expect(frigateApp.page.locator("#pageRoot")).toBeVisible();
      await frigateApp.page.evaluate(
        () => new Promise((resolve) => setTimeout(resolve, 1500)),
      );
      expect(work.requests).toHaveLength(0);
    });
  }
});

test("tells how a package was found @high @mobile", async ({ frigateApp }) => {
  const { page } = frigateApp;
  const [event] = JSON.parse(
    readFileSync("e2e/fixtures/mock-data/events.json", "utf-8"),
  );
  const found = {
    ...event,
    label: "package_left",
    sub_label: null,
    data: { ...event.data, found_by: "packages" },
  };
  await openPage(frigateApp, `/explore?event_id=${event.id}`, {
    mock: (page) =>
      page.route(/\/api\/events\?/, (route) =>
        route.fulfill({ json: [found] }),
      ),
  });
  await page.locator("[data-start]").first().click();
  await expect(
    page.getByText("Comparing the pictures from before and after"),
  ).toBeVisible();
  await expect(page.getByText("Package left").last()).toBeVisible();
  // it's not somebody who comes back
  await expect(page.getByRole("button", { name: /name/ })).toHaveCount(0);
});
