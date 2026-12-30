/**
 * Describing people with numbers, so that the server can recognize them: the same rules
 * as at Modal, and the work that devices do for the server.
 */
import { readFileSync } from "node:fs";
import type { Page } from "@playwright/test";
import { expect, test } from "../fixtures/frigate-test";
import { openPage, type Setup } from "../helpers/device-detection";
import { PeopleServer, seen } from "../helpers/people";
import { DAMAGED, packWork, VIDEO, WorkServer } from "../helpers/server-work";
import {
  cutOutFace,
  type FinderAnswers,
  type Point,
  readFaces,
} from "../../src/lib/people-recognition/faces";
import { type Pixels, scale } from "../../src/lib/people-recognition/pixels";
import {
  describe as describePerson,
  findFaceArea,
  type Models,
  pickFace,
  pickPerson,
  type Place,
} from "../../src/lib/people-recognition/portrait";

type Values = [color: number, row: number, column: number, value: number][];
type Sides = [number, number, number, number];
type Cell = {
  stride: number;
  row: number;
  column: number;
  is_face: number;
  is_thing: number;
  box: number[];
  points: number[];
};

/** The same ones as in frigate/test/test_modal_people.py. */
const CASES: {
  picture: [width: number, height: number];
  scaled: { part: Sides; size: [number, number]; values: Values }[];
  face: { points: Point[]; values: Values };
  finder: {
    size: [number, number];
    cells: Cell[];
    faces: { score: number; box: number[]; points: Point[] }[];
  };
  face_areas: { person: Sides; size: [number, number]; area: number[] }[];
  own_faces: {
    why: string;
    person: Sides;
    faces: Sides[];
    picked: number | null;
  }[];
  people: {
    why: string;
    size: [number, number];
    place: Place;
    boxes: Sides[];
    picked: number | null;
  }[];
} = JSON.parse(
  readFileSync("../frigate/test/fixtures/people_portraits.json", "utf-8"),
);

const toRectangle = ([left, top, width, height]: Sides) => ({
  left,
  top,
  width,
  height,
});

/** A smooth picture, in which it doesn't matter how exactly programs calculate. */
function drawWaves(): Pixels {
  const [width, height] = CASES.picture;
  const data = new Uint8Array(width * height * 4);

  for (let i = 0; i < data.length; i++) {
    const color = i % 4;
    const pixel = Math.floor(i / 4);
    const [x, y] = [pixel % width, Math.floor(pixel / width)];
    data[i] =
      color === 3
        ? 255
        : Math.round(
            128 + 100 * Math.sin(x / 9 + color) * Math.cos(y / 7 - color),
          );
  }

  return { width, height, data };
}

function expectValues(
  planes: Float32Array,
  [width, height]: [number, number],
  values: Values,
) {
  for (const [color, row, column, value] of values) {
    const at = (color * height + row) * width + column;
    // OpenCV only knows a few steps in between two pixels
    expect(Math.abs(planes[at] - value)).toBeLessThan(0.6);
  }
}

test.describe("People — the rules of describing them @medium", () => {
  const waves = drawWaves();

  test("scales pictures like OpenCV", () => {
    for (const { part, size, values } of CASES.scaled) {
      expectValues(scale(waves, toRectangle(part), ...size), size, values);
    }
  });

  test("turns faces upright like OpenCV", () => {
    const { points, values } = CASES.face;
    expectValues(cutOutFace(waves, points), [112, 112], values);
  });

  test("reads what the model for faces says", () => {
    const { size, cells, faces } = CASES.finder;
    const answers: FinderAnswers = {};

    for (const stride of [8, 16, 32]) {
      const count = (size[0] / stride) * (size[1] / stride);
      answers[`cls_${stride}`] = new Float32Array(count);
      answers[`obj_${stride}`] = new Float32Array(count);
      answers[`bbox_${stride}`] = new Float32Array(count * 4);
      answers[`kps_${stride}`] = new Float32Array(count * 10);
    }

    for (const { stride, row, column, ...cell } of cells) {
      const at = row * (size[0] / stride) + column;
      answers[`cls_${stride}`][at] = cell.is_face;
      answers[`obj_${stride}`][at] = cell.is_thing;
      answers[`bbox_${stride}`].set(cell.box, at * 4);
      answers[`kps_${stride}`].set(cell.points, at * 10);
    }

    const found = readFaces(answers, size[0]);
    expect(found).toHaveLength(faces.length);
    found.forEach(({ score, points, ...box }, i) => {
      const expected = faces[i];
      expect(score).toBeCloseTo(expected.score, 3);
      [box.left, box.top, box.width, box.height].forEach((value, k) =>
        expect(value).toBeCloseTo(expected.box[k], 1),
      );
      points.forEach((point, k) => {
        expect(point[0]).toBeCloseTo(expected.points[k][0], 1);
        expect(point[1]).toBeCloseTo(expected.points[k][1], 1);
      });
    });
  });

  test("searches for a face where it should be", () => {
    for (const { person, size, area } of CASES.face_areas) {
      const { left, top, width, height } = findFaceArea(
        toRectangle(person),
        ...size,
      );
      expect([left, top, left + width, top + height]).toEqual(area);
    }
  });

  for (const { why, person, faces, picked } of CASES.own_faces) {
    test(`chooses the face of somebody: ${why}`, () => {
      const found = faces.map((face) => ({
        ...toRectangle(face),
        score: 1,
        points: [],
      }));
      expect(pickFace(found, toRectangle(person))).toEqual(
        picked === null ? null : found[picked],
      );
    });
  }

  for (const { why, size, place, boxes, picked } of CASES.people) {
    test(`chooses who's at a place: ${why}`, () => {
      const found = boxes.map((box) => ({ label: "person", score: 0.5, box }));
      const cat = { label: "cat", score: 0.9, box: [0.4, 0.4, 0.5, 0.7] };
      expect(
        pickPerson(
          [...found, cat as unknown as (typeof found)[0]],
          place,
          ...size,
        ),
      ).toEqual(picked === null ? null : boxes[picked]);
    });
  }

  test("leaves out what's too small to tell anything", async () => {
    const asked: string[] = [];
    const models: Models = {
      findFaces: async (picture, width, height) => {
        asked.push(`${width}x${height}`);
        expect(picture).toHaveLength(3 * width * height);
        return Object.fromEntries(
          [8, 16, 32].flatMap((stride) =>
            ["cls", "obj", "bbox", "kps"].map((name) => [
              `${name}_${stride}`,
              new Float32Array(),
            ]),
          ),
        );
      },
      describeFace: async () => Float32Array.of(1),
      describeClothes: async (picture) => {
        expect(picture).toHaveLength(3 * 256 * 128);
        return Float32Array.of(2);
      },
    };
    const describeAt = (person: Sides) =>
      describePerson(waves, toRectangle(person), models);

    expect(await describeAt([5, 0, 20, 39])).toEqual({
      clothes: null,
      face: null,
    });
    expect(asked).toHaveLength(0);
    // the picture for the face is twice as large, and as wide as the model wants it
    expect(await describeAt([10, 0, 40, 40])).toEqual({
      clothes: Float32Array.of(2),
      face: null,
    });
    expect(asked).toEqual(["96x96"]);
  });
});

const KIND = "face-1+body-1";
/** Tells what it was given, instead of describing it. */
const DESCRIBER = `
  self.onmessage = ({ data: { number, request } }) => {
    const { picture, box, models, baseUrl } = request;
    const width = picture.displayWidth ?? picture.width;
    picture.close();
    const isRight =
      models.kind === "${KIND}" && baseUrl.endsWith("/browser_models/");
    self.postMessage(
      isRight
        ? {
            number,
            response: {
              description: {
                clothes: new Float32Array(256).fill(0.5),
                face: { numbers: new Float32Array(128).fill(-2), width },
              },
              runTime: 5,
            },
          }
        : { number, error: "Not what the server said" },
    );
  };
`;
const numbers = (count: number, value: number) =>
  Buffer.from(new Float32Array(count).fill(value).buffer).toString("base64");
const SOMEBODY = {
  clothes: numbers(256, 0.5),
  face: { numbers: numbers(128, -2), width: 640 },
};
/** The stand-in for detection sees somebody whose feet are there. */
const PLACE = [0.2, 0.6, 0.4];
const ELSEWHERE = [0.8, 0.6, 0.4];
const WHOLE = [0, 0, 1, 1];
const PICTURE = Buffer.from("a picture");

/** See frigate/people/package.py. */
function packKeyframes(
  id: string,
  pictures: { data: Buffer; place: number[] }[],
): Buffer {
  return packWork(
    {
      id,
      video: VIDEO,
      pictures: pictures.map(({ data, place }) => ({
        size: data.length,
        look: WHOLE,
        place,
        box: null,
      })),
    },
    pictures.map(({ data }) => data),
  );
}

const PACKAGE = packKeyframes("any", [{ data: PICTURE, place: PLACE }]);

/** Pictures from recordings to look for objects in. */
const packRecording = (count: number) =>
  packWork(
    {
      id: "any",
      camera: "front_door",
      min_score: 0.4,
      recordings: 1,
      ...VIDEO,
      pictures: Array.from({ length: count }, (_, i) => ({
        time: i,
        size: PICTURE.length,
        looks: [WHOLE],
      })),
    },
    Array.from({ length: count }, () => PICTURE),
  );

type Options = Omit<Setup, "mock"> & { isEnabled?: boolean };

/** The server also wants somebody to go over recordings again. */
const BOTH: Options = {
  config: { enabled: true, save: true },
  settings: { second_look: { enabled: true } },
};

/** Open a page of the app, whose server has people to describe. */
async function openWith(
  frigateApp: Parameters<typeof openPage>[0],
  path: string,
  { isEnabled = true, settings, ...setup }: Options = {},
) {
  const work = new WorkServer("people/next", "people/*/description");
  const secondLook = new WorkServer(
    "second_look/next",
    "second_look/*/results",
  );
  let modelRequests = 0;
  const mock = async (page: Page) => {
    await new PeopleServer(seen(["a"])).install(page);
    await work.install(page);
    await secondLook.install(page);
    await page.route("**/api/people/models", (route) => {
      modelRequests++;
      return route.fulfill({
        json: {
          finder: { file: "people_finder.onnx?v=1" },
          face: { file: "people_face.onnx?v=1" },
          body: { file: "people_body.onnx?v=1" },
          kind: KIND,
        },
      });
    });
    await page.route("**/assets/describer.worker*.js", (route) =>
      route.fulfill({ contentType: "text/javascript", body: DESCRIBER }),
    );
  };
  await openPage(frigateApp, path, {
    config: { enabled: true, save: false },
    settings: { people: { enabled: isEnabled }, ...settings },
    ...setup,
    mock,
  });
  return { work, secondLook, getModelRequests: () => modelRequests };
}

test.describe("People — devices describe them @medium @mobile", () => {
  test("describes who's in recordings", async ({ frigateApp }) => {
    const { work } = await openWith(frigateApp, "/people");
    await expect
      .poll(() => work.requests)
      .toEqual([{ page: expect.any(String), codecs: ["avc1"] }]);
    await work.next(
      packKeyframes("first", [
        { data: DAMAGED, place: PLACE },
        { data: PICTURE, place: PLACE },
        { data: PICTURE, place: ELSEWHERE },
      ]),
    );

    await expect
      .poll(() => work.results)
      .toEqual([
        {
          id: "first",
          page: work.requests[0].page,
          models: KIND,
          pictures: [null, SOMEBODY, {}],
        },
      ]);
    // it goes on
    await expect.poll(() => work.requests).toHaveLength(2);
  });

  test("describes who's in saved pictures", async ({ frigateApp }) => {
    const { page } = frigateApp;
    const { work } = await openWith(frigateApp, "/people");
    const photo = Buffer.from(
      await page.evaluate(async () => {
        const canvas = new OffscreenCanvas(640, 360);
        canvas.getContext("2d")!.fillRect(0, 0, 640, 360);
        const blob = await canvas.convertToBlob({ type: "image/webp" });
        return [...new Uint8Array(await blob.arrayBuffer())];
      }),
    );
    const box = [0.1, 0.1, 0.3, 0.9];
    await work.next(
      packWork(
        {
          id: "saved",
          video: null,
          pictures: [photo, DAMAGED].map(({ length }) => ({
            size: length,
            look: null,
            place: null,
            box,
          })),
        },
        [photo, DAMAGED],
      ),
    );
    await expect
      .poll(() => work.results.map(({ pictures }) => pictures))
      .toEqual([[SOMEBODY, null]]);
  });

  test("only asks for that where it may", async ({ frigateApp }) => {
    const { page, isMobile } = frigateApp;
    const { work } = await openWith(frigateApp, "/");
    await expect(page.locator("#pageRoot")).toBeVisible();

    if (!isMobile) {
      // computers do it along the way
      await expect.poll(() => work.requests).toHaveLength(1);
      return;
    }

    // phones may have a small battery, unless somebody waits for it
    await page.goto("/people");
    await expect.poll(() => work.requests).toHaveLength(1);
  });

  for (const [who, options] of [
    ["viewers don't", { isViewer: true }],
    ["nobody does it while it's off", { isEnabled: false }],
    [
      "devices that don't detect don't",
      { config: { enabled: false, save: false } },
    ],
  ] as [string, Options][]) {
    test(who, async ({ frigateApp }) => {
      const { page } = frigateApp;
      const { work, getModelRequests } = await openWith(
        frigateApp,
        options.isViewer ? "/" : "/people",
        options,
      );
      await expect(page.locator("#pageRoot")).toBeVisible();
      await page.evaluate(
        () => new Promise((resolve) => requestIdleCallback(resolve)),
      );
      expect(work.requests).toHaveLength(0);
      expect(getModelRequests()).toBe(0);
    });
  }

  test("notices that the server has got other models", async ({
    frigateApp,
  }) => {
    const { work, getModelRequests } = await openWith(frigateApp, "/people");
    work.isTooLate = true;
    await work.next(PACKAGE);
    await expect.poll(() => work.results).toHaveLength(1);
    expect(getModelRequests()).toBe(1);
    await work.next(PACKAGE);
    await expect.poll(() => work.results).toHaveLength(2);
    expect(getModelRequests()).toBe(2);
  });

  test("takes turns with checking recordings", async ({ frigateApp }) => {
    test.skip(frigateApp.isMobile, "Phones do neither of them along the way");
    const { work, secondLook } = await openWith(frigateApp, "/", BOTH);
    const count = () => work.requests.length + secondLook.requests.length;
    await expect.poll(count).toBe(1);

    for (let turn = 1; turn <= 4; turn++) {
      // only one of them has asked for something to do
      expect(count()).toBe(turn);
      expect(work.results.length + secondLook.results.length).toBe(turn - 1);
      await (work.requests.length > work.results.length
        ? work.next(PACKAGE)
        : secondLook.next(packRecording(1)));
      await expect.poll(count).toBe(turn + 1);
    }

    expect(work.results.length).toBe(2);
    expect(secondLook.results.length).toBe(2);
  });

  test("goes first if somebody waits for it", async ({ frigateApp }) => {
    test.skip(
      frigateApp.isMobile,
      "Phones don't check recordings by themselves",
    );
    const { page } = frigateApp;
    const { work, secondLook } = await openWith(frigateApp, "/", BOTH);
    const count = () => work.requests.length + secondLook.requests.length;
    await expect.poll(count).toBe(1);

    if (work.requests.length === 1) {
      await work.next(PACKAGE);
    }

    // that takes a while, as it's done along the way
    await secondLook.next(packRecording(2000));
    await expect.poll(() => secondLook.requests).toHaveLength(1);
    const before = work.requests.length;
    await page.getByRole("link", { name: "People" }).first().click();

    // one after the other, and nothing in between
    for (let turn = 1; turn <= 3; turn++) {
      await expect.poll(() => work.requests).toHaveLength(before + turn);
      await work.next(PACKAGE);
    }

    await expect.poll(() => work.requests).toHaveLength(before + 4);
    expect(secondLook.results).toHaveLength(0);
    expect(secondLook.requests).toHaveLength(1);
    await expect.poll(() => work.results).toHaveLength(before + 3);
  });
});
