/**
 * Listening to recordings for the server: the same rules as at Modal, and the work that
 * devices do.
 */
import { readFileSync } from "node:fs";
import type { Page } from "@playwright/test";
import { expect, test } from "../fixtures/frigate-test";
import { openPage, type Setup } from "../helpers/device-detection";
import { DAMAGED, packWork, WorkServer } from "../helpers/server-work";
import {
  findLoudness,
  findPieces,
  listen,
  type Model,
} from "../../src/lib/sound-recognition/listen";
import type {
  Heard,
  SoundClasses,
  SoundLimits,
} from "../../src/lib/sound-recognition/protocol";

/** Sound made of so many seconds of the same value each. */
type Parts = [seconds: number, value: number][];

/** The same ones as in frigate/test/test_modal_sounds.py. */
const CASES: {
  rate: number;
  /** The model here finds a class the likelier the more there is of its value. */
  values: number[];
  classes: SoundClasses;
  pieces: { length: number; starts: number[] }[];
  loudness: { parts: Parts; level: number }[];
  recordings: {
    why: string;
    parts: Parts;
    limits: SoundLimits;
    sounds: Heard["sounds"];
  }[];
} = JSON.parse(
  readFileSync("../frigate/test/fixtures/sound_listening.json", "utf-8"),
);

const makeSamples = (parts: Parts) =>
  Float32Array.from(
    parts.flatMap(([seconds, value]) =>
      Array<number>(Math.round(seconds * CASES.rate)).fill(value),
    ),
  );

const run: Model = async (samples, pieces) => {
  const size = samples.length / pieces;
  // the real one fails
  expect(size).toBeGreaterThanOrEqual(CASES.rate);
  expect(size).toBeLessThanOrEqual(10 * CASES.rate);

  return Float32Array.from(
    Array.from({ length: pieces }, (_, number) => {
      const piece = samples.subarray(number * size, (number + 1) * size);
      return CASES.values.map(
        (value) => piece.filter((sample) => sample === value).length / size,
      );
    }).flat(),
  );
};

test.describe("Sounds — the same rules as at Modal @low", () => {
  test("covers everything", () => {
    for (const { length, starts } of CASES.pieces) {
      const found = findPieces(length);
      expect(found, `${length} s`).toHaveLength(starts.length);
      found.forEach((start, index) =>
        expect(start).toBeCloseTo(starts[index], 5),
      );
    }
  });

  test("tells how loud it is", () => {
    for (const { parts, level } of CASES.loudness) {
      expect(
        findLoudness(makeSamples(parts), CASES.rate),
        JSON.stringify(parts),
      ).toBeCloseTo(level, 3);
    }
  });

  for (const { why, parts, limits, sounds } of CASES.recordings) {
    test(`tells what can be heard when: ${why}`, async () => {
      const heard = await listen(
        run,
        makeSamples(parts),
        CASES.rate,
        CASES.classes,
        limits,
      );
      expect(Object.keys(heard.sounds)).toEqual(Object.keys(sounds));

      for (const [label, numbers] of Object.entries(sounds)) {
        numbers.forEach((number, index) =>
          expect(heard.sounds[label][index]).toBeCloseTo(number, 4),
        );
      }
    });
  }
});

const MODEL = { file: "sounds.onnx?v=1", id: "first", rate: 16_000 };
const CLASSES = { bark: [74, 75], siren: [396] };
const LIMITS = { bark: 0.3, siren: 0.25 };
const HEARD: Heard = { loudness: -20, sounds: { bark: [0.9, 1, 2.5] } };

/** Hears the same in everything, and remembers what it was given. */
const LISTENER = `
  self.asked = [];
  self.onmessage = ({ data: { number, request } }) => {
    const { model, baseUrl, samples, classes, limits } = request;
    self.asked.push({
      seconds: samples.length / model.rate,
      level: samples[0],
      classes,
      limits,
    });
    const isRight =
      model.file === "${MODEL.file}" && baseUrl.endsWith("/browser_models/");
    self.postMessage(
      isRight
        ? { number, response: { heard: ${JSON.stringify(HEARD)}, runTime: 5 } }
        : { number, error: "Not what the server said" },
    );
  };
`;

type Asked = {
  seconds: number;
  level: number;
  classes: SoundClasses;
  limits: SoundLimits;
};

/** Not every browser that runs the tests can decode the sound of cameras. */
const DECODER = `
  window.OfflineAudioContext = class {
    constructor(channels, length, rate) {
      this.rate = rate;
    }
    async decodeAudioData(data) {
      const bytes = new Uint8Array(data);
      if (bytes[0] !== 0xff) {
        throw new DOMException("Damaged", "EncodingError");
      }
      // a second for each byte, with one of two channels louder than the other
      return {
        length: bytes.length * this.rate,
        numberOfChannels: 2,
        getChannelData: (channel) =>
          new Float32Array(bytes.length * this.rate).fill(channel ? 0.5 : 0.25),
      };
    }
  };
`;

/** A frame of AAC in which nothing can be heard, for 1,024 samples. */
const SILENCE = Buffer.from([
  0xff, 0xf1, 0x60, 0x40, 0x01, 0x7f, 0xfc, 0x01, 0x18, 0x20, 0x07,
]);

/** See frigate/sounds/package.py. */
const packSounds = (id: string, recordings: Buffer[], limits = LIMITS) =>
  packWork(
    {
      id,
      classes: CLASSES,
      recordings: recordings.map(({ length }) => ({ size: length, limits })),
    },
    recordings,
  );

const PACKAGE = packSounds("any", [Buffer.from([0xff])]);

/** What the stand-in for the model was given. */
const getAsked = async (page: Page): Promise<Asked[]> =>
  (await page
    .workers()
    .find((worker) => worker.url().includes("/listener.worker"))
    ?.evaluate(() => (self as unknown as { asked: Asked[] }).asked)) ?? [];

type Sounds = { enabled?: boolean; listen?: string[] };
type Options = Omit<Setup, "cameras"> & {
  /** What is different in the settings of all cameras. */
  sounds?: Sounds;
  decoder?: string;
};

/** Open a page of the app, whose server has recordings to listen to. */
async function openWith(
  frigateApp: Parameters<typeof openPage>[0],
  path: string,
  { sounds = {}, decoder = DECODER, mock, ...setup }: Options = {},
) {
  const work = new WorkServer<{ model: string; recordings: (Heard | null)[] }>(
    "sounds/next",
    "sounds/*",
  );
  let modelRequests = 0;
  await openPage(frigateApp, path, {
    config: { enabled: true, save: false },
    ...setup,
    cameras: Object.fromEntries(
      ["front_door", "backyard", "garage"].map((camera) => [
        camera,
        { sounds },
      ]),
    ),
    mock: async (page) => {
      await mock?.(page);
      await work.install(page);
      await page.route("**/api/sounds/model", (route) => {
        modelRequests++;
        return route.fulfill({ json: MODEL });
      });
      await page.route("**/assets/listener.worker*.js", (route) =>
        route.fulfill({ contentType: "text/javascript", body: LISTENER }),
      );
      await page.addInitScript({ content: decoder });
    },
  });
  return { work, getModelRequests: () => modelRequests };
}

test.describe("Sounds — devices listen to recordings @medium @mobile", () => {
  test("tells the server what can be heard", async ({ frigateApp }) => {
    const { page, isMobile } = frigateApp;
    const { work } = await openWith(frigateApp, "/");
    // phones only get what's remarkable, since they may have to pay for the rest
    const request = { page: expect.any(String), brief: isMobile };
    await expect.poll(() => work.requests).toEqual([request]);
    await work.next(
      packSounds("first", [
        Buffer.from([0xff, 0]),
        DAMAGED,
        Buffer.from([0xff, 0, 0]),
      ]),
    );

    await expect
      .poll(() => work.results)
      .toEqual([
        {
          id: "first",
          page: work.requests[0].page,
          model: MODEL.id,
          recordings: [HEARD, null, HEARD],
        },
      ]);
    expect(await getAsked(page)).toEqual(
      [2, 3].map((seconds) => ({
        seconds,
        // that's both channels together
        level: 0.375,
        classes: CLASSES,
        limits: LIMITS,
      })),
    );
    // it goes on
    await expect.poll(() => work.requests).toEqual([request, request]);
  });

  test("decodes what cameras record", async ({ frigateApp }) => {
    const { page } = frigateApp;
    const { work } = await openWith(frigateApp, "/", { decoder: "" });
    const canPlay = await page.evaluate(
      () => new Audio().canPlayType("audio/aac") !== "",
    );
    test.skip(!canPlay, "This browser can't play AAC");

    await expect.poll(() => work.requests).toHaveLength(1);
    await work.next(
      packSounds("real", [Buffer.concat(Array(125).fill(SILENCE)), DAMAGED]),
    );
    await expect
      .poll(() => work.results.map(({ recordings }) => recordings))
      .toEqual([[HEARD, null]]);
    const [{ seconds, level }] = await getAsked(page);
    // decoders may leave out the first frame, and add some samples
    expect(Math.abs(seconds - 8)).toBeLessThan(0.15);
    expect(level).toBe(0);
  });

  test("leaves it to others if it can't play sound", async ({ frigateApp }) => {
    const { page } = frigateApp;
    const { work, getModelRequests } = await openWith(frigateApp, "/", {
      decoder: "delete window.OfflineAudioContext;",
    });
    await expect(page.locator("#pageRoot")).toBeVisible();
    await page.evaluate(
      () => new Promise((resolve) => requestIdleCallback(resolve)),
    );
    expect(work.requests).toHaveLength(0);
    expect(getModelRequests()).toBe(0);
  });

  test("doesn't wait until others have looked at pictures", async ({
    frigateApp,
  }) => {
    test.skip(
      frigateApp.isMobile,
      "Phones don't look at recordings along the way",
    );
    const pictures = new WorkServer(
      "second_look/next",
      "second_look/*/results",
    );
    const { work } = await openWith(frigateApp, "/", {
      config: { enabled: true, save: true },
      settings: { second_look: { enabled: true } },
      mock: (page) => pictures.install(page),
    });
    await expect.poll(() => pictures.requests).toHaveLength(1);
    await expect.poll(() => work.requests).toHaveLength(1);
    await work.next(PACKAGE);
    await expect.poll(() => work.results).toHaveLength(1);
    expect(pictures.results).toHaveLength(0);
  });

  test("phones only listen where they detect anyway", async ({
    frigateApp,
  }) => {
    const { page, isMobile } = frigateApp;
    const { work } = await openWith(frigateApp, "/explore");
    await expect(page.locator("#pageRoot")).toBeVisible();

    if (!isMobile) {
      await expect.poll(() => work.requests).toHaveLength(1);
      return;
    }

    await page.evaluate(
      () => new Promise((resolve) => requestIdleCallback(resolve)),
    );
    expect(work.requests).toHaveLength(0);
    await page.getByRole("link", { name: "Live" }).click();
    await expect.poll(() => work.requests).toHaveLength(1);
  });

  for (const [who, options] of [
    ["viewers don't", { isViewer: true }],
    ["nobody does it while it's off", { sounds: { enabled: false } }],
    [
      "nobody has to for what the server knows by itself",
      { sounds: { listen: ["co_alarm"] } },
    ],
    [
      "devices that don't detect don't",
      { config: { enabled: false, save: false } },
    ],
  ] as [string, Options][]) {
    test(who, async ({ frigateApp }) => {
      const { page } = frigateApp;
      const { work, getModelRequests } = await openWith(
        frigateApp,
        "/",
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

  test("notices that the server has got another model", async ({
    frigateApp,
  }) => {
    const { work, getModelRequests } = await openWith(frigateApp, "/");
    await work.next(PACKAGE);
    await expect.poll(() => work.results).toHaveLength(1);
    work.isTooLate = true;
    await work.next(PACKAGE);
    await expect.poll(() => work.results).toHaveLength(2);
    expect(getModelRequests()).toBe(1);
    await work.next(PACKAGE);
    await expect.poll(() => work.results).toHaveLength(3);
    expect(getModelRequests()).toBe(2);
  });

  test("says goodbye, so that the server doesn't wait for it", async ({
    frigateApp,
  }) => {
    const { page, isMobile } = frigateApp;
    const goodbyes: { page: string }[] = [];
    const { work } = await openWith(frigateApp, "/");
    await page.route("**/api/sounds/leave", (route) => {
      expect(route.request().headers()["x-csrf-token"]).toBe("1");
      goodbyes.push(route.request().postDataJSON());
      return route.fulfill({ json: { success: true } });
    });
    await expect.poll(() => work.requests).toHaveLength(1);
    expect(goodbyes).toHaveLength(0);

    const goodbye = { page: work.requests[0].page };

    // the page is closed
    await page.evaluate(() => window.dispatchEvent(new Event("pagehide")));
    await expect.poll(() => goodbyes).toEqual([goodbye]);

    // it has only been away for a moment
    await work.next(PACKAGE);
    await expect.poll(() => work.requests).toHaveLength(2);

    if (isMobile) {
      // phones only do it in the live view
      await page.getByRole("link", { name: "Explore" }).click();
      await expect.poll(() => goodbyes).toEqual([goodbye, goodbye]);
    }
  });
});
