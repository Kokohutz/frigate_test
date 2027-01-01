/**
 * Devices that show a live video listen along, and everybody sees what can be heard at
 * the video.
 */
import type { Page } from "@playwright/test";
import { expect, test } from "../fixtures/frigate-test";
import { openPage, type Setup } from "../helpers/device-detection";
import { keepFromBefore } from "../helpers/kept";
import {
  installLiveVideos,
  VideoServer,
  videoSettings,
} from "../helpers/live-video";
import {
  makeFlac,
  makePiece,
  PIECE_SIZE,
  SOUND_RATE,
  SOUND_TRACKS,
  startSound,
} from "../helpers/live-sound";
import { LiveSound } from "../../src/lib/sound-recognition/liveSound";
import { REPEAT, SoundNews } from "../../src/lib/sound-recognition/soundNews";

/** What arrives through a web socket. */
const toMessage = (data: Buffer) =>
  data.buffer.slice(
    data.byteOffset,
    data.byteOffset + data.length,
  ) as ArrayBuffer;

test.describe("Live sound — taken out of the video @low", () => {
  const describe = (codec: keyof typeof SOUND_TRACKS) => {
    const sound = new LiveSound();
    sound.take(toMessage(startSound(SOUND_TRACKS[codec])));
    return sound;
  };

  test("a telephone's sound becomes a WAV file", () => {
    const sound = describe("flac");
    expect(sound.rate).toBe(SOUND_RATE);
    expect(sound.length).toBe(0);
    expect(sound.latest(1)).toBeNull();

    // frames have numbers, which take from one byte to four
    const starts = [0, 127, 128, 2047, 2048, 65535, 65536, 2000000];
    const samples = [-32768, -2, 0, 1, 255, 32767];

    for (const start of starts) {
      sound.take(
        toMessage(makePiece(makeFlac(samples, start), start, samples.length)),
      );
    }

    expect(sound.length).toBeCloseTo(
      (starts.length * samples.length) / SOUND_RATE,
      9,
    );
    const file = Buffer.from(sound.latest(1)!);
    expect(file.toString("latin1", 0, 4)).toBe("RIFF");
    expect(file.readUInt32LE(4)).toBe(file.length - 8);
    expect(file.toString("latin1", 8, 16)).toBe("WAVEfmt ");
    // plain samples in one channel, the rate, bytes per second, per sample, and bits
    expect([20, 22, 32, 34].map((at) => file.readUInt16LE(at))).toEqual([
      1, 1, 2, 16,
    ]);
    expect([24, 28].map((at) => file.readUInt32LE(at))).toEqual([
      SOUND_RATE,
      2 * SOUND_RATE,
    ]);
    expect(file.readUInt32LE(40)).toBe(file.length - 44);
    expect(
      Array.from({ length: (file.length - 44) / 2 }, (_, i) =>
        file.readInt16LE(44 + 2 * i),
      ),
    ).toEqual(starts.flatMap(() => samples));
  });

  test("AAC gets the headers that it needs in a file", () => {
    const sound = describe("aac");
    expect(sound.rate).toBe(48000);
    const frames = [Buffer.alloc(300, 1), Buffer.alloc(2100, 2)];
    frames.forEach((frame, i) =>
      sound.take(toMessage(makePiece(frame, 1024 * i, 1024))),
    );
    expect(sound.length).toBeCloseTo(2048 / 48000, 9);

    const file = Buffer.from(sound.latest(1)!);
    let at = 0;

    for (const frame of frames) {
      const header = file.subarray(at, at + 7);
      const size =
        ((header[3] & 3) << 11) | (header[4] << 3) | (header[5] >> 5);
      // AAC without a checksum, its plain kind, 48,000 samples per second, two channels
      expect([header[0], header[1]]).toEqual([0xff, 0xf1]);
      expect(header[2] >> 6).toBe(1);
      expect((header[2] >> 2) & 15).toBe(3);
      expect(((header[2] & 1) << 2) | (header[3] >> 6)).toBe(2);
      expect(size).toBe(7 + frame.length);
      expect(file.subarray(at + 7, at + size).equals(frame)).toBe(true);
      at += size;
    }

    expect(at).toBe(file.length);
  });

  test("keeps the latest ten seconds", () => {
    const sound = describe("flac");
    const pieces = 12 * (SOUND_RATE / PIECE_SIZE);

    for (let i = 0; i < pieces; i++) {
      const samples = Array<number>(PIECE_SIZE).fill(i);
      const at = i * PIECE_SIZE;
      sound.take(toMessage(makePiece(makeFlac(samples, at), at)));
    }

    const lengthOf = (file: Uint8Array) => (file.length - 44) / 2 / SOUND_RATE;
    expect(sound.length).toBe(12);
    expect(lengthOf(sound.latest(60)!)).toBe(10);
    const latest = Buffer.from(sound.latest(3)!);
    expect(lengthOf(latest)).toBe(3);
    expect(latest.readInt16LE(44)).toBe(pieces - 24);
    expect(latest.readInt16LE(latest.length - 2)).toBe(pieces - 1);
  });

  test("leaves out what isn't sound, or can't be read", () => {
    const samples = Array<number>(PIECE_SIZE).fill(1);
    const sound = describe("flac");
    const frame = makeFlac(samples, 0);
    const compressed = Buffer.from(frame);
    compressed[8] = 0x10;

    for (const piece of [
      // the video
      makePiece(frame, 0, PIECE_SIZE, 1),
      makePiece(compressed, 0),
      makePiece(Buffer.alloc(3), 0),
      makePiece(frame, 0).subarray(0, 50),
      Buffer.from("no video at all"),
      Buffer.alloc(0),
    ]) {
      sound.take(toMessage(piece));
    }

    expect(sound.length).toBe(0);
    sound.take(toMessage(makePiece(frame, 0)));
    expect(sound.length).toBe(PIECE_SIZE / SOUND_RATE);

    // another video without sound
    sound.take(toMessage(startSound("")));
    expect(sound.rate).toBe(0);
    expect(sound.length).toBe(0);
    sound.take(toMessage(makePiece(frame, 0)));
    expect(sound.latest(1)).toBeNull();
  });

  test("the server hears at once about what's new, and sometimes about the rest", () => {
    const news = new SoundNews();
    expect(news.note({}, 0)).toBeNull();
    expect(news.note({ bark: [0.5, 100, 900] }, 1000)).toEqual({
      bark: [0.5, 100, 900],
    });
    expect(news.note({ bark: [0.9, 1100, 1900] }, 2000)).toBeNull();
    expect(news.note({ bark: [0.7, 1000, 2900] }, 3000)).toBeNull();
    // everything since then comes along
    expect(news.note({ siren: [0.6, 3000, 4000] }, 4000)).toEqual({
      bark: [0.9, 1000, 2900],
      siren: [0.6, 3000, 4000],
    });
    // the last one isn't lost, even if nothing can be heard anymore
    expect(news.note({ bark: [0.4, 4000, 4900] }, 5000)).toBeNull();
    expect(news.note({}, 4000 + REPEAT - 1)).toBeNull();
    expect(news.note({}, 4000 + REPEAT)).toEqual({ bark: [0.4, 4000, 4900] });
    expect(news.note({}, 4000 + 3 * REPEAT)).toBeNull();
  });
});

const MODEL = { file: "sounds.onnx?v=1", id: "first", rate: 16_000 };

type Wanted = {
  classes: Record<string, number[]>;
  limits: Record<string, number>;
  sure: Record<string, number>;
  alike: Record<string, string>;
};

const WANTED: Wanted = {
  classes: { bark: [75, 76], siren: [396] },
  limits: { bark: 0.3, siren: 0.25 },
  sure: { bark: 0.3, siren: 0.25 },
  alike: {},
};

/**
 * Stands in for the model, and remembers what it was given.
 *
 * @param hear Code that says what there is to hear, by how many `seconds` it gets
 * @param runTime How many milliseconds it says that it has taken
 */
const listener = (hear: string, runTime = 5) => `
  self.asked = [];
  self.onmessage = ({ data: { number, request } }) => {
    const { model, samples, limits } = request;
    const seconds = samples.length / model.rate;
    self.asked.push({ seconds, loudest: samples.reduce((a, b) => Math.max(a, b), 0), limits });
    const sounds = ${hear};
    const response = { heard: { loudness: -20, sounds }, runTime: ${runTime} };
    self.postMessage({ number, response });
  };
`;

/** Takes a dog for a siren if there isn't much to hear. */
const LISTENER = listener(`seconds < 4
  ? { bark: [0.7, 0, 3], siren: [0.5, 1, 3] }
  : { bark: [0.9, 1, 4.5] }`);

type Asked = {
  seconds: number;
  loudest: number;
  limits: Record<string, number>;
};

/** What the stand-in for the model was given. */
const getAsked = async (page: Page): Promise<Asked[]> =>
  (await page
    .workers()
    .find((worker) => worker.url().includes("/listener.worker"))
    ?.evaluate(() => (self as unknown as { asked: Asked[] }).asked)) ?? [];

type Told = {
  model: string;
  rate: number;
  loudness: number;
  sounds: Record<string, [number, number, number]>;
};

/** Open the live view of a camera whose video has sound. */
async function openLive(
  app: Parameters<typeof openPage>[0],
  {
    loudness = 0.1,
    sounds = {},
    wanted = WANTED,
    model = LISTENER,
    ...setup
  }: Omit<Setup, "cameras" | "mock" | "settings"> & {
    /** Of the tone in the video, up to 1. */
    loudness?: number;
    /** What is different in the settings for sounds. */
    sounds?: object;
    /** What the server wants to know, if anything. */
    wanted?: Wanted | null;
    /** Stands in for the model. */
    model?: string;
  } = {},
) {
  const server = new VideoServer(undefined, loudness);
  const models: string[] = [];
  const questions: string[] = [];
  const told: Told[] = [];
  await openPage(app, "/#front_door", {
    config: { enabled: true, save: false },
    ...setup,
    settings: videoSettings(),
    cameras: { front_door: { sounds } },
    mock: async (page) => {
      await installLiveVideos(page, { front_door: server });
      await page.route("**/api/sounds/model", (route) => {
        models.push(route.request().url());
        return route.fulfill({ json: MODEL });
      });
      await page.route("**/api/sounds/live/**", (route) => {
        const request = route.request();

        if (request.method() === "POST") {
          expect(new URL(request.url()).pathname).toMatch(/\/front_door$/);
          told.push(request.postDataJSON());
          return route.fulfill({ json: { success: true } });
        }

        questions.push(request.url().split("/api/")[1]);
        return wanted
          ? route.fulfill({ json: wanted })
          : route.fulfill({ status: 404, json: {} });
      });
      await page.route("**/assets/listener.worker*.js", (route) =>
        route.fulfill({ contentType: "text/javascript", body: model }),
      );
    },
  });
  await expect.poll(() => server.connections.length).toBeGreaterThan(0);
  return { server, models, questions, told };
}

/** Wait until the page has nothing to do anymore. */
const rest = (page: Page) =>
  page.evaluate(() => new Promise((resolve) => requestIdleCallback(resolve)));

/** Let the video go on until something happens, as cameras never stop. */
const playUntil = (server: VideoServer, find: () => unknown) =>
  expect
    .poll(
      async () => {
        // the page may have asked for it once more
        server.connections.at(-1)!.send(1);
        return Boolean(await find());
      },
      { timeout: 15_000 },
    )
    .toBe(true);

test.describe("Live sound — devices listen along @medium @mobile", () => {
  test("tells the server what can be heard, though the video is muted", async ({
    frigateApp,
  }) => {
    const { page } = frigateApp;
    const { server, questions, told } = await openLive(frigateApp);
    const element = page.locator("video").first();
    await playUntil(server, () => told.length);
    expect(
      await element.evaluate((v: HTMLVideoElement) => v.readyState > 2),
    ).toBe(true);
    expect(await element.evaluate((v: HTMLVideoElement) => v.muted)).toBe(true);
    expect(questions).toEqual([`sounds/live/front_door?rate=${SOUND_RATE}`]);
    const [{ model, rate, loudness, sounds }] = told;
    expect({ model, rate }).toEqual({ model: MODEL.id, rate: SOUND_RATE });
    // a tone is 3 dB below its peaks
    expect(loudness).toBeCloseTo(-23, 0);
    // it takes what both pieces have in common, and when that was
    expect(Object.keys(sounds)).toEqual(["bark"]);
    const [likelihood, start, end] = sounds.bark;
    expect(likelihood).toBe(0.7);
    expect(start - end).toBeCloseTo(3.5, 3);
    expect(end).toBeGreaterThanOrEqual(0.5);

    const [short, long] = await getAsked(page);
    expect(short.seconds).toBe(3);
    expect(long.seconds).toBe(5);
    expect(short.limits).toEqual(WANTED.limits);
    expect(long.limits).toEqual(WANTED.limits);

    for (const { loudest } of [short, long]) {
      expect(loudest).toBeCloseTo(0.1, 2);
    }

    // it goes on, without asking again
    await playUntil(server, async () => (await getAsked(page)).length >= 4);
    expect(questions).toHaveLength(1);
  });

  test("leaves open what it is if it could be one of two sounds", async ({
    frigateApp,
  }) => {
    const { page } = frigateApp;
    const { server, told } = await openLive(frigateApp, {
      wanted: {
        classes: { siren: [396], car_alarm: [310] },
        limits: { siren: 0.3, car_alarm: 0.04 },
        sure: { siren: 0.4 },
        alike: { siren: "car_alarm" },
      },
      // it gets two pieces each time
      model: listener(`[
        { siren: [0.5, 0, 3], car_alarm: [0.05, 0, 3] },
        { siren: [0.35, 0, 3] },
        { siren: [0.6, 0, 3] },
      ][Math.min(2, (self.asked.length - 1) >> 1)]`),
    });
    await playUntil(server, () => told.length);
    expect(Object.keys(told[0].sounds)).toEqual(["siren"]);
    expect(told[0].sounds.siren[0]).toBe(0.6);
    const asked = await getAsked(page);
    expect(asked.length).toBeGreaterThanOrEqual(6);
    expect(asked[0].limits).toEqual({ siren: 0.3, car_alarm: 0.04 });
  });

  test("doesn't bother with silence", async ({ frigateApp }) => {
    const { page } = frigateApp;
    const { server, models, questions, told } = await openLive(frigateApp, {
      loudness: 0,
    });
    await playUntil(server, () => models.length);
    await rest(page);
    expect(questions).toEqual([]);
    expect(told).toEqual([]);
    expect(await getAsked(page)).toEqual([]);
  });

  test("takes a break of a minute if the server doesn't need it", async ({
    frigateApp,
  }) => {
    const { page } = frigateApp;
    await page.clock.install();
    const { server, questions, told } = await openLive(frigateApp, {
      wanted: null,
    });
    await playUntil(server, () => questions.length);
    let seconds = 0;
    await playUntil(server, () => ++seconds > 5);
    await rest(page);
    expect(questions).toHaveLength(1);

    await page.clock.fastForward(61_000);
    // the video had stood still for too long
    await expect.poll(() => server.connections.length).toBe(2);
    await playUntil(server, () => questions.length === 2);
    expect(told).toEqual([]);
  });

  test("lets slow devices rest in between", async ({ frigateApp }) => {
    const { page } = frigateApp;
    await page.clock.install();
    const { server } = await openLive(frigateApp, {
      // for half a minute
      model: listener("{}", 2_000),
    });
    await playUntil(server, async () => (await getAsked(page)).length);
    let seconds = 0;
    await playUntil(server, () => ++seconds > 5);
    await rest(page);
    expect(await getAsked(page)).toHaveLength(1);

    await page.clock.fastForward(30_000);
    await playUntil(server, async () => (await getAsked(page)).length === 2);
  });

  for (const [who, options] of [
    ["viewers don't listen", { isViewer: true }],
    ["nobody does if sounds are off", { sounds: { enabled: false } }],
    [
      "nobody does for what the server knows by itself",
      { sounds: { listen: ["co_alarm"] } },
    ],
    [
      "devices that don't detect don't",
      { config: { enabled: false, save: false } },
    ],
  ] as [string, Parameters<typeof openLive>[1]][]) {
    test(who, async ({ frigateApp }) => {
      const { page } = frigateApp;
      const { server, models, questions } = await openLive(frigateApp, options);
      const element = page.locator("video").first();
      await playUntil(server, () =>
        element.evaluate((v: HTMLVideoElement) => v.currentTime > 1),
      );
      server.connections[0].send(6);
      await rest(page);
      expect(models).toEqual([]);
      expect(questions).toEqual([]);
    });
  }
});

test.describe("Live sound — seen at the video @medium @mobile", () => {
  /** Opens all cameras, and returns how to tell the page what could be heard when. */
  const openAll = async (
    app: Parameters<typeof openPage>[0],
    setup: Partial<Setup> = {},
  ) => {
    await app.page.clock.install();
    await openPage(app, "/", setup);
    await expect.poll(() => app.ws.isReady).toBe(true);
    const now = await app.page.evaluate(() => Date.now() / 1000);
    return {
      now,
      front: app.page.locator('[data-camera="front_door"]').first(),
      back: app.page.locator('[data-camera="backyard"]').first(),
      /** @param sounds When each could be heard the last time, in seconds */
      hear: (sounds: Record<string, number>, camera = "front_door") =>
        app.ws.send(
          "audio_detections",
          JSON.stringify({
            [camera]: Object.fromEntries(
              Object.entries(sounds).map(([label, time]) => [
                label,
                { id: label, score: 0.9, last_detection: time },
              ]),
            ),
          }),
        ),
    };
  };

  test("names what can be heard, for as long as it's news", async ({
    frigateApp,
  }) => {
    const { page } = frigateApp;
    const { now, front, back, hear } = await openAll(frigateApp);
    const siren = front.getByText("Siren", { exact: true });
    hear({ siren: now });
    await expect(siren).toBeVisible();
    await expect(back.getByText("Siren")).toHaveCount(0);

    // it goes on
    await page.clock.fastForward(12_000);
    hear({ siren: now + 12 });
    await page.clock.fastForward(12_000);
    await expect(siren).toBeVisible();
    await page.clock.fastForward(4_000);
    await expect(siren).toHaveCount(0);

    // somebody has listened to the recording, and knows better when it was over
    hear({ siren: now + 14, shatter: now + 28 });
    const alarm = front.getByText("Breaking Glass", { exact: true });
    await expect(alarm).toBeVisible();
    await expect(siren).toHaveCount(0);
    // whoever looks at the page shouldn't miss that
    await expect(alarm.locator("..")).toHaveCSS(
      "background-color",
      "rgb(185, 28, 28)",
    );
  });

  test("isn't about what somebody has found in older recordings", async ({
    frigateApp,
  }) => {
    const { now, front, hear } = await openAll(frigateApp);
    hear({ bark: now - 40, crying: now - 10 });
    await expect(front.getByText("Crying Baby")).toBeVisible();
    await expect(front.getByText("Barking Dog")).toHaveCount(0);

    // that's news to the page, but nothing to worry about anymore
    hear({ meow: now - 31, siren: now });
    await expect(front.getByText("Siren", { exact: true })).toBeVisible();
  });

  test("goes by the server's clock", async ({ frigateApp }) => {
    // this device is an hour ahead
    const ahead = 3600;
    const { now, front, hear } = await openAll(frigateApp, {
      mock: (page) =>
        page.route("**/api/profiles**", (route) =>
          route.fulfill({
            json: { profiles: [], active_profile: null, last_activated: {} },
            headers: {
              date: new Date(Date.now() - 1000 * ahead).toUTCString(),
            },
          }),
        ),
    });
    hear({ bark: now - ahead - 2 });
    await expect(front.getByText("Barking Dog")).toBeVisible();
  });

  test("leaves room for everything else at small pictures", async ({
    frigateApp,
  }) => {
    const { page } = frigateApp;
    const { now, front, hear } = await openAll(frigateApp);
    frigateApp.ws.sendCameraActivity({
      front_door: {
        motion: true,
        objects: ["person", "car", "dog"].map((label) => ({
          id: label,
          label,
          score: 0.9,
          box: [0, 0, 10, 10],
          area: 100,
          ratio: 1,
          region: [0, 0, 320, 320],
          current_zones: [],
        })),
      },
    });
    hear({ fire_alarm: now, siren: now, crying: now, bark: now });
    const names = front.getByText("Smoke Alarm");
    // what's most important comes first
    await expect(names).toHaveText(
      "Smoke Alarm, Barking Dog, Crying Baby, and Siren",
    );
    const badge = names.locator("..");

    for (const width of [320, 390, 768, 1280]) {
      await page.setViewportSize({ width, height: 800 });
      await expect
        .poll(async () => {
          const [tile, box, ...icons] = await Promise.all(
            [front, badge, ...(await badge.locator("svg").all())].map(
              async (element) => (await element.boundingBox())!,
            ),
          );
          const bottom = box.y + box.height;
          const right = box.x + box.width;
          return (
            box.x > tile.x &&
            // the other end is for the camera's name and the dot for movement
            right < tile.x + 0.75 * tile.width &&
            bottom < tile.y + tile.height &&
            // one line, in which each picture is there completely or not at all
            box.height === 24 &&
            icons.length === 4 &&
            icons[0].y < bottom &&
            icons.every(
              (icon) =>
                icon.y >= bottom ||
                (icon.y > box.y &&
                  icon.y + icon.height < bottom &&
                  icon.x > box.x &&
                  icon.x + icon.width < right),
            )
          );
        })
        .toBe(true);
    }
  });

  test("doesn't cover the camera's name", async ({ frigateApp }) => {
    const { page } = frigateApp;
    await keepFromBefore(page, "displayCameraNames:admin", true);
    const { now, front, hear } = await openAll(frigateApp, {
      cameras: {
        front_door: { friendly_name: "Driveway and the way to the garden" },
      },
    });
    hear({ fire_alarm: now, bark: now });
    const name = front.getByText("Driveway and the way to the garden");
    const badge = front.getByText("Smoke Alarm").locator("..");
    await expect(name).toBeVisible();

    for (const width of [320, 390, 768, 1280]) {
      await page.setViewportSize({ width, height: 800 });
      await expect
        .poll(async () => {
          const [tile, above, box] = await Promise.all(
            [front, name.locator(".."), badge].map(
              async (element) => (await element.boundingBox())!,
            ),
          );
          const isNextToIt = box.x + box.width < above.x;
          return (
            (isNextToIt || box.y >= above.y + above.height) &&
            above.x > tile.x &&
            above.x + above.width < tile.x + tile.width &&
            // all of them are as high up as there's room for
            (isNextToIt ? box.y : above.y) < tile.y + 12
          );
        })
        .toBe(true);
    }
  });
});
