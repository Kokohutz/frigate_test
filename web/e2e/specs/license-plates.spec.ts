/**
 * Reading license plates: the rules of finding them, and the work that devices do in
 * recordings and live.
 */
import { readFileSync } from "node:fs";
import type { Page } from "@playwright/test";
import { expect, test } from "../fixtures/frigate-test";
import { openPage, type Setup, WORKER } from "../helpers/device-detection";
import { openLivePicture } from "../helpers/live-picture";
import { PeopleServer } from "../helpers/people";
import { packWork, VIDEO, WorkServer } from "../helpers/server-work";
import type { Box, Detection } from "../../src/lib/browser-detection/boxes";
import type { Pixels } from "../../src/lib/people-recognition/pixels";
import { scale } from "../../src/lib/people-recognition/pixels";
import { pack, type PackedPlate } from "../../src/lib/plate-recognition/packed";
import {
  belongsTo,
  findVehicleArea,
  type PlateReaders,
  readPlate,
} from "../../src/lib/plate-recognition/plate";
import type { PlateLook } from "../../src/lib/plate-recognition/protocol";
import {
  findVehicles,
  pickVehicle,
} from "../../src/lib/plate-recognition/vehicles";

type Sides = [number, number, number, number];

/** The program at Modal has to do the same, see frigate/test/test_modal_plates.py. */
const CASES: {
  belongs: { why: string; plate: Sides; others: Sides[]; belongs: boolean }[];
  car: Sides;
  size: [width: number, height: number];
  picks: {
    why: string;
    vehicles: Box[];
    place: [x: number, y: number];
    picked: number | null;
  }[];
  found: Detection[];
  vehicles: Box[];
} = JSON.parse(
  readFileSync("../frigate/test/fixtures/license_plates.json", "utf-8"),
);

const toRectangle = ([left, top, right, bottom]: Sides) => ({
  left,
  top,
  width: right - left,
  height: bottom - top,
});

test.describe("License plates — the rules of reading them @high @mobile", () => {
  for (const { why, plate, others, belongs } of CASES.belongs) {
    test(`a plate ${belongs ? "belongs" : "doesn't belong"} to a car if ${why}`, () => {
      expect(
        belongsTo(
          toRectangle(plate),
          toRectangle(CASES.car),
          others.map(toRectangle),
        ),
      ).toBe(belongs);
    });
  }

  /** Every pixel has another color. */
  const PICTURE: Pixels = {
    width: 400,
    height: 200,
    data: Uint8Array.from({ length: 400 * 200 * 4 }, (_, i) => {
      const pixel = Math.floor(i / 4);
      const [x, y] = [pixel % 400, Math.floor(pixel / 400)];
      return [x / 2, y, (x + y) / 3, 255][i % 4];
    }),
  };
  const WHOLE_CAR = toRectangle([0, 0, 400, 200]);

  /** Models that find plates at these places, and read the same on each. */
  function makeReaders(...plates: [score: number, place: Sides][]) {
    const asked: { find?: Float32Array; read?: Uint8Array } = {};
    const readers: PlateReaders = {
      finder: { width: 30, height: 20 },
      reader: { width: 16, height: 8, margin: 0.1 },
      find: async (picture) => {
        asked.find = picture;
        return {
          scores: Float32Array.from(plates.map(([score]) => score)),
          boxes: Float32Array.from(
            plates.flatMap(([, [left, top, right, bottom]]) => [
              (left + right) / 2 / 400,
              (top + bottom) / 2 / 200,
              (right - left) / 400,
              (bottom - top) / 200,
            ]),
          ),
        };
      },
      read: async (picture) => {
        asked.read = picture;
        return Float32Array.of(0, 0.5, 1);
      },
    };
    return { asked, readers };
  }

  test("gives the models what they expect", async () => {
    const { asked, readers } = makeReaders([0.9, [100, 120, 200, 150]]);
    const plate = await readPlate(PICTURE, WHOLE_CAR, [], readers);

    expect(plate!.width).toBeCloseTo(100, 3);
    expect([...plate!.shares]).toEqual([0, 128, 255]);
    const { left, top, width, height } = plate!.area;
    [left, top, width, height].forEach((side, i) =>
      expect(side).toBeCloseTo([90, 117, 120, 36][i], 3),
    );

    const seen = scale(PICTURE, WHOLE_CAR, 30, 20);
    expect(asked.find).toHaveLength(3 * 30 * 20);
    expect(asked.find![700]).toBeCloseTo(seen[700] / 255, 5);
    // all colors of a pixel are next to each other here
    const colors = scale(PICTURE, plate!.area, 16, 8);
    expect(asked.read).toHaveLength(3 * 16 * 8);
    const pixel = 3 * 16 + 5;
    for (const color of [0, 1, 2]) {
      expect(asked.read![3 * pixel + color]).toBe(
        Math.round(colors[color * 16 * 8 + pixel]),
      );
    }
  });

  test("reads the surest plate of the car", async () => {
    const { readers } = makeReaders(
      [0.5, [10, 10, 60, 30]],
      // of a car that's closer
      [0.9, [300, 150, 380, 170]],
      [0.7, [100, 20, 170, 40]],
      [0.6, [200, 20, 290, 40]],
    );
    const car = toRectangle([0, 0, 400, 180]);
    const closer = toRectangle([280, 50, 400, 200]);
    const plate = await readPlate(PICTURE, car, [car, closer], readers);
    expect(plate!.width).toBeCloseTo(70, 3);
  });

  test("leaves out what can't be read", async () => {
    const read = (score: number, width: number, enlarged?: number) =>
      readPlate(
        PICTURE,
        WHOLE_CAR,
        [],
        makeReaders([score, [100, 100, 100 + width, 120]]).readers,
        enlarged,
      );
    expect(await read(0.29, 100)).toBeNull();
    expect(await read(0.31, 29)).toBeNull();
    expect((await read(0.31, 31))!.width).toBeCloseTo(31, 3);
    // it's twice as large in the picture of the camera
    expect((await read(0.31, 20, 0.5))!.width).toBeCloseTo(40, 3);
    expect(await readPlate(PICTURE, WHOLE_CAR, [], makeReaders().readers)).toBe(
      null,
    );
  });

  test("looks at a bit more than the car, but not outside of the picture", () => {
    const size = { width: 400, height: 200 };
    expect(findVehicleArea(toRectangle([100, 50, 200, 150]), size)).toEqual(
      toRectangle([97, 47, 203, 153]),
    );
    expect(findVehicleArea(toRectangle([0, 100, 100, 200]), size)).toEqual(
      toRectangle([0, 97, 103, 200]),
    );
  });

  test("knows a vehicle only once, whatever it's called", () => {
    expect(findVehicles(CASES.found)).toEqual(CASES.vehicles);
  });

  for (const { why, vehicles, place, picked } of CASES.picks) {
    test(`picks ${picked === null ? "no" : "the"} vehicle at a place if ${why}`, () => {
      const [width, height] = CASES.size;
      const found = pickVehicle(vehicles, place, { width, height });
      expect(found).toBe(picked === null ? null : vehicles[picked]);
    });
  }

  test("sends the picture with the widest plate that isn't too large", () => {
    const look = (width: number, size: number): PlateLook => ({
      shares: Uint8Array.of(width),
      width: width + 0.123,
      picture: new Uint8Array(size).fill(width),
    });
    const packed = pack([look(60, 2), look(90, 30_000), look(80, 3)]);
    expect(packed).toEqual({
      looks: [60, 90, 80].map((width) => ({
        shares: Buffer.from([width]).toString("base64"),
        width: width + 0.1,
      })),
      picture: Buffer.from([80, 80, 80]).toString("base64"),
    });
    expect(pack([])).toEqual({ looks: [], picture: null });
  });
});

const KIND = "reader-1";
/** What the server says about its models. */
const MODELS = {
  kind: KIND,
  finder: { file: "plates_finder.onnx?v=1", width: 384, height: 384 },
  reader: {
    file: "plates_reader.onnx?v=1",
    width: 128,
    height: 64,
    margin: 0.1,
  },
};

/**
 * Tells how wide the picture is instead of the plate, and remembers what it was asked.
 * It doesn't see any plate if self.isHidden.
 */
const READER = `
  self.asked = [];
  self.onmessage = ({ data: { number, request } }) => {
    const { picture, vehicle, everything, models, baseUrl } = request;
    const width = picture.displayWidth ?? picture.width;
    self.asked.push({ width, vehicle, everything });
    picture.close();
    const isRight =
      models.kind === "${KIND}" && baseUrl.endsWith("/browser_models/");
    self.postMessage(
      isRight
        ? {
            number,
            response: {
              look: self.isHidden ? null : {
                shares: new Uint8Array(370).fill(7),
                width,
                picture: Uint8Array.of(1, 2, 3),
              },
              runTime: 5,
            },
          }
        : { number, error: "Not what the server said" },
    );
  };
`;
/** What it says about a plate. */
const lookOf = (width: number) => ({
  shares: Buffer.alloc(370, 7).toString("base64"),
  width,
});
const PICTURE_OF_PLATE = Buffer.from([1, 2, 3]).toString("base64");

/** What the stand-in was asked to read. */
type Asked = { width: number; vehicle: Sides; everything: Sides[] };

const findReader = (page: Page) =>
  page.workers().find((worker) => worker.url().includes("/reader.worker"));

const getAsked = async (page: Page): Promise<Asked[]> =>
  (await findReader(page)?.evaluate(
    () => (self as unknown as { asked: Asked[] }).asked,
  )) ?? [];

type Options = Omit<Setup, "mock"> & { isEnabled?: boolean; path?: string };

const withPlates = (isEnabled: boolean) => ({
  front_door: { plates: { enabled: isEnabled } },
});

async function installReader(page: Page) {
  const requests: string[] = [];
  await page.route("**/api/plates/models", (route) => {
    requests.push(route.request().url());
    return route.fulfill({ json: MODELS });
  });
  await page.route("**/assets/reader.worker*.js", (route) =>
    route.fulfill({ contentType: "text/javascript", body: READER }),
  );
  return requests;
}

const PICTURE = Buffer.from("a picture");
/** The decoder gives up there. */
const BROKEN = Buffer.from([1]);
/** Where the stand-in for detection sees a car, and somebody in front of it. */
const SEEN: Sides = [0.1, 0.2, 0.3, 0.6];
const DETECTOR = WORKER.replace(
  "const detections = [",
  `$&{ label: "car", score: 0.95, box: ${JSON.stringify(SEEN)} },
   { label: "person", score: 0.9, box: [0.7, 0.1, 0.8, 0.6] },`,
).replace(
  `{ label: "person", score: 0.912345, box: [0.1, 0.2, 0.3, 0.6] },`,
  "",
);

type PackedLook = { number: number; area: Sides; place: [number, number] };

/** See frigate/plates/package.py. */
const packVehicle = (
  id: string,
  ...runs: { pictures: Buffer[]; looks: PackedLook[] }[]
) =>
  packWork(
    {
      id,
      video: VIDEO,
      runs: runs.map(({ pictures, looks }) => ({
        sizes: pictures.map(({ length }) => length),
        looks,
      })),
    },
    runs.flatMap(({ pictures }) => pictures),
  );

const ALL: Sides = [0, 0, 1, 1];
const RIGHT_HALF: Sides = [0.5, 0, 1, 1];
const PACKAGE = packVehicle("any", {
  pictures: [PICTURE],
  looks: [{ number: 0, area: ALL, place: [0.2, 0.6] }],
});

/** Open a page of the app, whose server has vehicles to look at. */
async function openWith(
  frigateApp: Parameters<typeof openPage>[0],
  { isEnabled = true, path = "/", ...setup }: Options = {},
) {
  const work = new WorkServer<{ models: string; plate: PackedPlate | null }>(
    "plates/next",
    "plates/*/answer",
  );
  const people = new WorkServer("people/next", "people/*/description");
  let modelRequests: string[] = [];
  const mock = async (page: Page) => {
    await new PeopleServer([]).install(page);
    await people.install(page);
    await work.install(page);
    modelRequests = await installReader(page);
  };
  await openPage(frigateApp, path, {
    config: { enabled: true, save: false },
    cameras: withPlates(isEnabled),
    worker: DETECTOR,
    ...setup,
    mock,
  });
  return { work, people, getModelRequests: () => modelRequests.length };
}

test.describe("License plates — computers read them in recordings @high", () => {
  test.skip(
    ({ frigateApp }) => frigateApp.isMobile,
    "Phones only do it where somebody waits for that",
  );

  test("reads them in several pictures of a vehicle", async ({
    frigateApp,
  }) => {
    const { page } = frigateApp;
    const { work } = await openWith(frigateApp);
    await expect
      .poll(() => work.requests)
      .toEqual([{ page: expect.any(String), codecs: ["avc1"] }]);
    await work.next(
      packVehicle(
        "first",
        {
          pictures: [PICTURE, PICTURE, PICTURE, PICTURE],
          looks: [
            { number: 1, area: ALL, place: [0.2, 0.6] },
            // it's at the same place of this part
            { number: 3, area: RIGHT_HALF, place: [0.6, 0.6] },
          ],
        },
        {
          pictures: [PICTURE],
          looks: [{ number: 0, area: RIGHT_HALF, place: [0.9, 0.6] }],
        },
      ),
    );
    await expect
      .poll(() => work.results)
      .toEqual([
        {
          id: "first",
          page: work.requests[0].page,
          models: KIND,
          plate: {
            looks: [lookOf(640), lookOf(320)],
            picture: PICTURE_OF_PLATE,
          },
        },
      ]);
    // not in the last one, where it's somewhere else
    const look = { vehicle: SEEN, everything: [SEEN] };
    expect(await getAsked(page)).toEqual([
      { width: 640, ...look },
      { width: 320, ...look },
    ]);
    // it goes on
    await expect.poll(() => work.requests).toHaveLength(2);
  });

  test("tells whether it has seen none, or couldn't look", async ({
    frigateApp,
  }) => {
    const { page } = frigateApp;
    const { work } = await openWith(frigateApp);
    const plates = () => work.results.map(({ plate }) => plate);
    await work.next(PACKAGE);
    await expect.poll(plates).toHaveLength(1);
    await findReader(page)!.evaluate(() => {
      Object.assign(self, { isHidden: true });
    });
    await work.next(PACKAGE);
    await expect.poll(plates).toHaveLength(2);
    expect(plates()[1]).toEqual({ looks: [], picture: null });

    const looks: PackedLook[] = [
      { number: 0, area: ALL, place: [0.2, 0.6] },
      { number: 1, area: ALL, place: [0.2, 0.6] },
    ];
    await work.next(
      packVehicle("broken", { pictures: [BROKEN, PICTURE], looks }),
    );
    await expect.poll(plates).toHaveLength(3);
    expect(plates()[2]).toBeNull();

    // what came before the damage still counts
    await findReader(page)!.evaluate(() => {
      Object.assign(self, { isHidden: false });
    });
    await work.next(
      packVehicle("half", { pictures: [PICTURE, BROKEN], looks }),
    );
    await expect.poll(plates).toHaveLength(4);
    expect(plates()[3]?.looks).toEqual([lookOf(640)]);
  });

  test("notices that the server has got other models", async ({
    frigateApp,
  }) => {
    const { work, getModelRequests } = await openWith(frigateApp);
    work.isTooLate = true;
    await work.next(PACKAGE);
    await expect.poll(() => work.results).toHaveLength(1);
    expect(getModelRequests()).toBe(1);
    await work.next(PACKAGE);
    await expect.poll(() => work.results).toHaveLength(2);
    expect(getModelRequests()).toBe(2);
  });

  test("says goodbye, so that the server doesn't wait for it", async ({
    frigateApp,
  }) => {
    const { page } = frigateApp;
    const goodbyes: { page: string }[] = [];
    const { work } = await openWith(frigateApp);
    await page.route("**/api/plates/leave", (route) => {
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

  for (const [who, options] of [
    ["viewers don't", { isViewer: true }],
    ["nobody does it while it's off", { isEnabled: false }],
  ] as [string, Options][]) {
    test(who, async ({ frigateApp }) => {
      const { work } = await openWith(frigateApp, options);
      await expect(frigateApp.page.locator("#pageRoot")).toBeVisible();
      await frigateApp.page.evaluate(
        () => new Promise((resolve) => setTimeout(resolve, 1500)),
      );
      expect(work.requests).toHaveLength(0);
    });
  }
});

test.describe("License plates — whatever somebody waits for goes first @high @mobile", () => {
  const settings = { people: { enabled: true } };

  for (const [where, path] of [
    ["their page", "/people?plates"],
    ["the page of a vehicle", "/people?name=Our+van&label=car"],
  ]) {
    test(`plates do on ${where}`, async ({ frigateApp }) => {
      const { work, people } = await openWith(frigateApp, { path, settings });
      await expect.poll(() => work.requests).toHaveLength(1);
      await work.next(PACKAGE);
      await expect.poll(() => work.requests).toHaveLength(2);
      expect(people.requests).toHaveLength(0);

      // phones don't do anything else
      if (!frigateApp.isMobile) {
        await work.next("done");
        await expect.poll(() => people.requests).toHaveLength(1);
      }
    });
  }

  test("people do on theirs", async ({ frigateApp }) => {
    const path = "/people";
    const { work, people } = await openWith(frigateApp, { path, settings });
    await expect.poll(() => people.requests).toHaveLength(1);
    expect(work.requests).toHaveLength(0);

    if (!frigateApp.isMobile) {
      await people.next("done");
      await expect.poll(() => work.requests).toHaveLength(1);
    }
  });
});

/** In a picture that's 1280 pixels wide, that's 320 and 128 pixels. */
const CLOSE: Sides = [0.3, 0.3, 0.55, 0.7];
const FAR_AWAY: Sides = [0.7, 0.3, 0.8, 0.5];

type Answer = { plate: string | null; is_sure: boolean; name: string | null };

/** Plays the server, which gets told what the plates of its objects say. */
class SeenServer {
  readonly told: { id: string; models: string; plate: PackedPlate }[] = [];
  answer: { status: number; json?: Answer } = { status: 404 };
  /** How often it was asked for its models. */
  modelRequests: string[] = [];

  async install(page: Page) {
    this.modelRequests = await installReader(page);
    await page.route("**/api/plates/seen/*", (route) => {
      const id = route.request().url().split("/").at(-1)!;
      this.told.push({ id, ...route.request().postDataJSON() });
      return route.fulfill(this.answer);
    });
  }

  /** All looks that have arrived. */
  get looks() {
    return this.told.flatMap(({ plate }) => plate.looks);
  }
}

async function watchLive(
  frigateApp: Parameters<typeof openPage>[0],
  { isEnabled = true, ...setup }: Options = {},
) {
  const server = new SeenServer();
  const live = await openLivePicture(frigateApp, {
    config: { enabled: true, save: false },
    cameras: {
      front_door: {
        plates: { enabled: isEnabled },
        objects: { track: ["person", "car"] },
      },
    },
    ...setup,
    mock: (page) => server.install(page),
  });
  const { page, ws } = frigateApp;
  /** The server says that it follows a car there. */
  const follow = (
    id: string,
    place: Sides,
    { name, plate }: { name?: string; plate?: string } = {},
  ) =>
    ws.sendEvent({
      type: "update",
      before: {},
      after: {
        id,
        camera: "front_door",
        label: "car",
        box: place.map((v, i) => v * (i % 2 === 0 ? 1280 : 720)),
        sub_label: name && [name, 0.9],
        recognized_license_plate: plate && [plate, 0.9],
      },
    });
  return { live, server, follow, asked: () => getAsked(page) };
}

test.describe("License plates — whoever watches reads them @high @mobile", () => {
  const car = (box: Sides) => ({ label: "car", box });

  test("what a plate says appears at the vehicle", async ({ frigateApp }) => {
    const { live, server, follow, asked } = await watchLive(frigateApp);
    await live.show(car(CLOSE), car(FAR_AWAY));
    await expect(live.boxes).toHaveCount(2);
    await expect.poll(async () => (await asked()).length).toBeGreaterThan(0);
    // not the one of a car that's too small, but it could be mistaken for it
    for (const { width, vehicle, everything } of await asked()) {
      expect([width, vehicle]).toEqual([1280, CLOSE]);
      expect(everything).toEqual(expect.arrayContaining([CLOSE, FAR_AWAY]));
    }
    // the server has to know it first
    expect(server.told).toHaveLength(0);

    server.answer = {
      status: 200,
      json: { plate: "ABC123", is_sure: true, name: null },
    };
    follow("1.2-near", CLOSE);
    follow("1.2-far", FAR_AWAY);
    await expect(live.boxes.filter({ hasText: "ABC123" })).toHaveCount(1);
    expect(server.told.map(({ id, models }) => [id, models])).toEqual([
      ["1.2-near", KIND],
    ]);
    expect(server.looks).toContainEqual(lookOf(1280));
    expect(server.told[0].plate.picture).toBe(PICTURE_OF_PLATE);

    // that's all there is to find out
    const before = (await asked()).length;
    await live.look(10);
    expect(await asked()).toHaveLength(before);
  });

  test("looks again until the server is sure", async ({ frigateApp }) => {
    const { live, server, follow } = await watchLive(frigateApp);
    server.answer = {
      status: 200,
      json: { plate: "ABC12", is_sure: false, name: null },
    };
    await live.show(car(CLOSE));
    await expect(live.boxes).toHaveCount(1);
    follow("1.2-near", CLOSE);
    await expect
      .poll(() => server.looks.length, { timeout: 10_000 })
      .toBeGreaterThanOrEqual(3);
    await expect(live.boxes.filter({ hasText: "ABC12" })).toHaveCount(0);

    server.answer.json = { plate: "ABC123", is_sure: true, name: "Mail van" };
    await expect(live.boxes.filter({ hasText: "Mail van" })).toHaveCount(1, {
      timeout: 10_000,
    });
  });

  test("the server has the last word", async ({ frigateApp }) => {
    const { live, server, follow, asked } = await watchLive(frigateApp);
    server.answer = {
      status: 200,
      json: { plate: "ABC123", is_sure: true, name: null },
    };
    await live.show(car(CLOSE));
    await expect(live.boxes).toHaveCount(1);
    follow("1.2-near", CLOSE);
    await expect(live.boxes.filter({ hasText: "ABC123" })).toHaveCount(1);
    follow("1.2-near", CLOSE, { plate: "ABC123", name: "Anna's car" });
    await expect(live.boxes.filter({ hasText: "Anna's car" })).toHaveCount(1);
    await expect(live.boxes.filter({ hasText: "ABC123" })).toHaveCount(0);
    expect((await asked()).length).toBeLessThan(5);
  });

  test("shows at once what the server knows already", async ({
    frigateApp,
  }) => {
    const { live, follow, asked } = await watchLive(frigateApp);
    await live.show(car(CLOSE));
    await expect(live.boxes).toHaveCount(1);
    follow("1.2-near", CLOSE, { plate: "XY 42" });
    await expect(live.boxes.filter({ hasText: "XY 42" })).toHaveCount(1);
    // there's nothing left to find out, but one look may have begun before
    await live.look(20);
    expect((await asked()).length).toBeLessThanOrEqual(1);
  });

  test("keeps what it has read until the server knows the vehicle", async ({
    frigateApp,
  }) => {
    const { live, server, follow } = await watchLive(frigateApp);
    await live.show(car(CLOSE));
    follow("1.2-near", CLOSE);
    await expect.poll(() => server.told.length).toBeGreaterThan(0);
    const [{ plate }] = server.told;
    // from now on, there's nothing else to tell
    await findReader(frigateApp.page)!.evaluate(() => {
      Object.assign(self, { isHidden: true });
    });
    server.answer = {
      status: 200,
      json: { plate: "ABC123", is_sure: true, name: null },
    };
    await expect(live.boxes.filter({ hasText: "ABC123" })).toHaveCount(1);
    expect(server.told.at(-1)!.plate.looks.length).toBeGreaterThanOrEqual(
      plate.looks.length,
    );
  });

  test("looks at once when it comes closer", async ({ frigateApp }) => {
    const { live, asked } = await watchLive(frigateApp);
    await live.show(car(CLOSE));
    // it takes longer every time, about three seconds by then
    await expect
      .poll(async () => (await asked()).length, { timeout: 15_000 })
      .toBeGreaterThanOrEqual(5);
    const closer: Sides = [0.28, 0.27, 0.6, 0.75];
    await live.show(car(closer));
    await expect
      .poll(async () => (await asked()).map(({ vehicle }) => vehicle), {
        timeout: 2000,
      })
      .toContainEqual(closer);
  });

  test("gets the models again if the server has others", async ({
    frigateApp,
  }) => {
    const { live, server, follow } = await watchLive(frigateApp);
    server.answer = { status: 409 };
    await live.show(car(CLOSE));
    await expect(live.boxes).toHaveCount(1);
    follow("1.2-near", CLOSE);
    await expect.poll(() => server.modelRequests.length).toBeGreaterThan(1);
  });

  for (const [who, options] of [
    ["viewers don't", { isViewer: true }],
    ["nobody does it while it's off", { isEnabled: false }],
  ] as [string, Options][]) {
    test(who, async ({ frigateApp }) => {
      const { live } = await watchLive(frigateApp, options);
      await live.show(car(CLOSE));
      await expect(live.boxes).toHaveCount(1);
      await live.look(5);
      expect(findReader(frigateApp.page)).toBeUndefined();
    });
  }
});
