/**
 * What this device follows in a live video, told to the server look by look.
 *
 * The server can rest meanwhile if it hears everything, and when that was in the video.
 * It only asks for that where it helps.
 */
import type { Page } from "@playwright/test";
import { test, expect, type FrigateApp } from "../fixtures/frigate-test";
import { FakeHub, keepModel, openPage } from "../helpers/device-detection";
import { LivePicture, openLivePicture, WORKER } from "../helpers/live-picture";
import { installLiveVideo, videoSettings } from "../helpers/live-video";
import type { Planes } from "../../src/lib/browser-detection/planes";
import { makeTinyCopy } from "../../src/lib/browser-detection/tinyCopy";

type Look = [
  time: number,
  objects: [
    number: number,
    label: string,
    score: number,
    box: number[],
    hasMoved: boolean,
    isSure: boolean,
  ][],
];
type Tracks = {
  type: string;
  camera: string;
  stream: number;
  looks: Look[];
  tiny_copy: [time: number, pixels: string] | null;
  is_over: boolean;
};

const PERSON = {
  box: [0.1, 0.2, 0.3, 0.6] as [number, number, number, number],
};

/** What the server has heard so far. */
function tracksIn(hub: FakeHub) {
  return hub.messages.filter(
    ({ type }) => type === "tracked",
  ) as unknown as Tracks[];
}

/** Open the page of a camera whose video plays, while this device looks at it. */
async function openVideo(app: FrigateApp) {
  const { page } = app;
  let video!: Awaited<ReturnType<typeof installLiveVideo>>;
  const hub = await openPage(app, "/#front_door", {
    worker: WORKER,
    settings: videoSettings(),
    mock: async (page) => {
      await keepModel(page);
      video = await installLiveVideo(page);
    },
  });
  await expect.poll(() => page.workers().length).toBe(1);
  await expect.poll(() => video.connections.length).toBe(1);
  await expect.poll(() => hub.isConnected).toBe(true);
  return { hub, live: new LivePicture(page), ...video };
}

/** Pretend that another program covers the page, or that it's gone. */
async function setHidden(page: Page, isHidden: boolean) {
  await page.evaluate((isHidden) => {
    const values = {
      hidden: isHidden,
      visibilityState: isHidden ? "hidden" : "visible",
    };

    for (const [name, value] of Object.entries(values)) {
      Object.defineProperty(document, name, { value, configurable: true });
    }

    document.dispatchEvent(new Event("visibilitychange"));
  }, isHidden);
}

test.describe("Tracks for the server @high @mobile", () => {
  test("hears everything that's followed, and when that was", async ({
    frigateApp,
  }) => {
    const { hub, live, connections } = await openVideo(frigateApp);
    await live.show(PERSON);
    hub.track("front_door");
    connections[0].play();
    await expect.poll(() => tracksIn(hub).length).toBeGreaterThan(3);

    const tracks = tracksIn(hub);
    expect(tracks[0]).toMatchObject({ camera: "front_door", is_over: false });
    expect(new Set(tracks.map(({ stream }) => stream)).size).toBe(1);

    const looks = tracks.flatMap(({ looks }) => looks);
    const times = looks.map(([time]) => time);

    for (const [i, time] of times.entries()) {
      // the clip has ten pictures per second, and starts with the first of them
      expect(time * 10).toBeCloseTo(Math.round(time * 10), 1);
      expect(time - (times[i - 1] ?? -1)).toBeGreaterThan(0.149);
    }

    expect(times.at(-1)! - times[0]).toBeGreaterThan(1);
    expect(times.at(-1)).toBeLessThan(10);

    const [object] = looks.at(-1)![1];
    expect(object).toEqual([
      expect.any(Number),
      "person",
      0.9,
      PERSON.box,
      false,
      expect.any(Boolean),
    ]);
    // the same number all the time
    expect(
      new Set(looks.flatMap(([, objects]) => objects.map(([number]) => number)))
        .size,
    ).toBe(1);

    for (const { tiny_copy, looks } of tracks) {
      const [time, pixels] = tiny_copy!;
      expect(Math.abs(time - looks[0][0])).toBeLessThan(0.3);
      expect(Buffer.from(pixels, "base64")).toEqual(Buffer.alloc(32 * 18, 128));
    }
  });

  test("hears it when there's nobody", async ({ frigateApp }) => {
    const { hub, connections } = await openVideo(frigateApp);
    hub.track("front_door");
    connections[0].play();
    await expect.poll(() => tracksIn(hub).length).toBeGreaterThan(1);
    const looks = tracksIn(hub).flatMap(({ looks }) => looks);
    expect(looks.length).toBeGreaterThan(2);
    expect(looks.every(([, objects]) => objects.length === 0)).toBe(true);
  });

  test("hears nothing without asking", async ({ frigateApp }) => {
    const { hub, live, connections } = await openVideo(frigateApp);
    await live.show(PERSON);
    connections[0].play();
    hub.track("backyard");
    await live.look(10);
    expect(tracksIn(hub)).toEqual([]);

    hub.track("backyard", "front_door");
    await expect.poll(() => tracksIn(hub).length).toBeGreaterThan(1);
    hub.track();
    // what was on its way may still arrive
    await live.look(2);
    const count = tracksIn(hub).length;
    await live.look(8);
    expect(tracksIn(hub).length).toBe(count);
  });

  test("hears when nobody watches, and of the next video", async ({
    frigateApp,
  }) => {
    const { page } = frigateApp;
    const { hub, connections } = await openVideo(frigateApp);
    hub.track("front_door");
    connections[0].play();
    await expect.poll(() => tracksIn(hub).length).toBeGreaterThan(1);
    const { stream } = tracksIn(hub)[0];

    // another program covers the page
    await setHidden(page, true);
    await expect
      .poll(() => tracksIn(hub).at(-1))
      .toMatchObject({ stream, looks: [], is_over: true });

    await setHidden(page, false);
    await expect.poll(() => connections.length).toBe(2);
    connections[1].play();
    await expect.poll(() => tracksIn(hub).at(-1)!.is_over).toBe(false);
    const next = tracksIn(hub).at(-1)!;
    // its time starts from the beginning again, so it can't have the same number
    expect(next.stream).not.toBe(stream);
    expect(next.looks[0][0]).toBeLessThan(2);

    // and now somebody goes to another page, where phones don't help the server at all
    await page.locator('a[href="/explore"]:visible').first().click();
    await expect
      .poll(
        () =>
          !hub.isConnected ||
          tracksIn(hub).some(
            (tracks) => tracks.stream === next.stream && tracks.is_over,
          ),
      )
      .toBe(true);
  });

  test("has to ask again after a new connection", async ({ frigateApp }) => {
    const { hub, live, connections } = await openVideo(frigateApp);
    hub.track("front_door");
    connections[0].play();
    await expect.poll(() => tracksIn(hub).length).toBeGreaterThan(1);

    await hub.hangUp();
    await expect.poll(() => hub.connections, { timeout: 15_000 }).toBe(2);
    const count = tracksIn(hub).length;
    await live.look(8);
    expect(tracksIn(hub).length).toBe(count);
  });

  test("hears nothing about a picture without times", async ({
    frigateApp,
  }) => {
    const hub = new FakeHub();
    // the player for browsers that can't do better draws on a canvas
    const live = await openLivePicture(frigateApp, { hub });
    await live.show(PERSON);
    await expect.poll(() => hub.isConnected).toBe(true);
    hub.track("front_door");
    await live.look(15);
    expect(tracksIn(hub)).toEqual([]);
  });
});

test.describe("Tiny copies @high", () => {
  /** A picture that gets brighter from left to right, and has a dark lower half. */
  function makePlanes(width: number, height: number): Planes {
    const stride = width + 5;
    const offset = 7;
    const data = new Uint8Array(offset + stride * height);

    for (let y = 0; y < height; y++) {
      for (let x = 0; x < width; x++) {
        data[offset + y * stride + x] =
          y < height / 2 ? Math.floor((x / width) * 200) : 10;
      }
    }

    return {
      data,
      width,
      height,
      brightness: { offset, stride },
    } as unknown as Planes;
  }

  for (const [width, height] of [
    [640, 360],
    [3840, 2160],
    [320, 240],
    // smaller than the number of places that are read
    [64, 36],
  ]) {
    test(`${width} by ${height}`, () => {
      const copy = makeTinyCopy(null as never, makePlanes(width, height));
      expect(copy).toHaveLength(32 * 18);
      const row = (y: number) => [...copy.slice(y * 32, (y + 1) * 32)];

      for (const [x, value] of row(3).entries()) {
        expect(Math.abs(value - ((x + 0.5) / 32) * 200)).toBeLessThan(3);
      }

      expect(new Set(row(9))).toEqual(new Set([10]));
      expect(row(17)).toEqual(row(9));
    });
  }
});
