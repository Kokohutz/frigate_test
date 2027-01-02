/**
 * Finding tracked objects by words without AI on the server: computers tell what saved
 * pictures show, and the device of whoever searches gets the words ready.
 */
import { readFileSync } from "node:fs";
import type { Page } from "@playwright/test";
import { expect, type FrigateApp, test } from "../fixtures/frigate-test";
import { openPage, type Setup } from "../helpers/device-detection";
import { packWork, WorkServer } from "../helpers/server-work";
import type { PictureSearchState } from "../../src/types/pictureSearch";
import { fit, packNumbers } from "../../src/lib/pictures/fit";

const KIND = "colors-1";
const MODEL = {
  kind: KIND,
  file: "pictures.onnx?v=1",
  side: 32,
  scale: 200,
  packages: { numbers: [], numbers_of_others: [] },
};
/** Tells the average of each color, for pictures of 32 by 32 pixels. */
const COLORS_MODEL = Buffer.from(
  "CAgSADqCAQohCgZwaXhlbHMSBG1lYW4iEUdsb2JhbEF2ZXJhZ2VQb29sChgKBG1lYW4SB251bWJlcnMi" +
    "B0ZsYXR0ZW4SBmNvbG9yc1ogCgZwaXhlbHMSFgoUCAESEAoCCAEKAggDCgIIIAoCCCBiGQoHbnVtYmVy" +
    "cxIOCgwIARIICgIIAQoCCANCBAoAEBE=",
  "base64",
);
const WORD_MODEL = {
  kind: KIND,
  file: "words.onnx?v=1",
  length: 4,
  numbers: 3,
};
/** Adds up four pieces of words, with three numbers each. */
const SUM_MODEL = Buffer.from(
  "CAg6iQEKMwoGcGllY2VzCgRheGlzEgdudW1iZXJzIglSZWR1Y2VTdW0qDwoIa2VlcGRpbXMYAKABAhID" +
    "c3VtKhQIARAHQgRheGlzSggBAAAAAAAAAFocCgZwaWVjZXMSEgoQCAESDAoCCAEKAggECgIIA2IZCgdu" +
    "dW1iZXJzEg4KDAgBEggKAggBCgIIA0IECgAQEQ==",
  "base64",
);

const unpack = (numbers: string) =>
  Array.from(new Int8Array(Buffer.from(numbers, "base64")));

/** A picture with one color. */
const plain = (width: number, height: number, color: number[]) => ({
  width,
  height,
  data: Uint8Array.from(
    Array.from({ length: width * height }, () => [...color, 255]).flat(),
  ),
});

test.describe("Search by words — getting pictures ready @high @mobile", () => {
  /** The program at Modal does the same, see frigate/test/test_modal_pictures.py. */
  test("puts all of a picture into a square", () => {
    const at = (square: Float32Array, color: number, x: number, y: number) =>
      square[(color * 64 + y) * 64 + x];

    const wide = fit(plain(160, 80, [255, 0, 0]), 64);
    expect([0, 1, 2].map((color) => at(wide, color, 32, 32))).toEqual([
      1, -1, -1,
    ]);
    // gray above and below
    expect(at(wide, 0, 32, 15)).toBeCloseTo(0, 1);
    expect(at(wide, 0, 32, 16)).toBe(1);
    expect(at(wide, 0, 32, 47)).toBe(1);
    expect(at(wide, 0, 32, 48)).toBeCloseTo(0, 1);

    const high = fit(plain(20, 40, [0, 0, 255]), 64);
    expect(at(high, 2, 15, 0)).toBeCloseTo(0, 1);
    expect(at(high, 2, 16, 0)).toBe(1);

    // there's always something left
    expect(at(fit(plain(1000, 2, [255, 0, 0]), 64), 0, 5, 31)).toBe(1);
  });

  test("packs numbers, of which only the direction matters", () => {
    for (const size of [1, 0.001]) {
      const numbers = Float32Array.from([1, -0.5, 0, 0.25], (n) => n * size);
      expect(unpack(packNumbers(numbers))).toEqual([127, -63, 0, 32]);
    }
  });
});

type Meanings = { kind: string; meanings: (string | null)[] };

/** Open the app, whose server has pictures to look at. */
async function openWith(
  app: FrigateApp,
  setup: Omit<Setup, "mock"> = {},
  isEnabled = true,
) {
  const work = new WorkServer<Meanings>(
    "picture_search/next",
    "picture_search/*/answer",
  );
  const requests: string[] = [];
  await openPage(app, "/", {
    config: { enabled: true, save: false },
    settings: { picture_search: { enabled: isEnabled } },
    ...setup,
    mock: async (page) => {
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
    },
  });
  return { work, requests };
}

/** Let the browser store a picture with one color. */
async function paint(page: Page, color: string, type: string) {
  const picture = await page.evaluate(
    async ([color, type]) => {
      const canvas = new OffscreenCanvas(40, 40);
      const context = canvas.getContext("2d")!;
      context.fillStyle = color;
      context.fillRect(0, 0, 40, 40);
      const blob = await canvas.convertToBlob({ type, quality: 1 });
      return Array.from(new Uint8Array(await blob.arrayBuffer()));
    },
    [color, type],
  );
  return Buffer.from(picture);
}

const packAlbum = (id: string, pictures: Buffer[]) =>
  packWork({ id, pictures: pictures.map(({ length }) => length) }, pictures);

test.describe("Search by words — computers look at pictures @high", () => {
  test.skip(
    ({ frigateApp }) => frigateApp.isMobile,
    "The model is too large for phones",
  );

  test("tells the server what they show", async ({ frigateApp }) => {
    const { page } = frigateApp;
    const { work, requests } = await openWith(frigateApp);
    await expect
      .poll(() => work.requests)
      .toEqual([{ page: expect.any(String) }]);
    await work.next(
      packAlbum("first", [
        await paint(page, "rgb(255 0 0)", "image/webp"),
        Buffer.from("no picture"),
        await paint(page, "rgb(0 0 255)", "image/jpeg"),
      ]),
    );
    await expect.poll(() => work.results, { timeout: 15_000 }).toHaveLength(1);

    const [{ id, kind, meanings }] = work.results;
    expect([id, kind, meanings[1]]).toEqual(["first", KIND, null]);
    const colors = [
      [127, -127, -127],
      [-127, -127, 127],
    ];

    for (const [i, color] of colors.entries()) {
      const numbers = unpack(meanings[2 * i]!);
      color.forEach((value, k) =>
        expect(Math.abs(numbers[k] - value)).toBeLessThan(6),
      );
    }

    // it goes on with the same model
    await work.next(
      packAlbum("second", [await paint(page, "rgb(0 255 0)", "image/png")]),
    );
    await expect.poll(() => work.results).toHaveLength(2);
    expect(unpack(work.results[1].meanings[0]!)).toEqual([-127, 127, -127]);
    expect(requests).toEqual(["about the model", "the model"]);
  });

  test("says goodbye, so that the server doesn't wait for it", async ({
    frigateApp,
  }) => {
    const { page } = frigateApp;
    const goodbyes: { page: string }[] = [];
    const { work } = await openWith(frigateApp);
    await page.route("**/api/picture_search/leave", (route) => {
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

test.describe("Search by words — who doesn't look @high @mobile", () => {
  for (const [who, isEnabled, isViewer, isOnPhone] of [
    ["viewers don't", true, true, false],
    ["nobody does it while it's off", false, false, false],
    ["phones don't", true, false, true],
  ] as const) {
    test(who, async ({ frigateApp }) => {
      test.skip(
        isOnPhone && !frigateApp.isMobile,
        "Computers do, see the tests above",
      );
      const { work } = await openWith(frigateApp, { isViewer }, isEnabled);
      await expect(frigateApp.page.locator("#pageRoot")).toBeVisible();
      await frigateApp.page.evaluate(
        () => new Promise((resolve) => setTimeout(resolve, 1500)),
      );
      expect(work.requests).toHaveLength(0);
    });
  }
});

const [EVENT, OTHER] = JSON.parse(
  readFileSync("e2e/fixtures/mock-data/events.json", "utf-8"),
) as { id: string; data: object }[];

/** Knows what was searched for, and answers like frigate/api/picture_search.py. */
class SearchServer {
  /** Whose numbers it has. */
  readonly known = new Set<string>();
  readonly given: { text: string; kind: string; numbers: string }[] = [];
  readonly searches: URLSearchParams[] = [];
  results: object[] = [
    { ...EVENT, search_source: "thumbnail", search_distance: 0.1 },
    { ...OTHER, search_source: "description", search_distance: 0 },
  ];
  /** Just before they get searched for. */
  forgetsThem = false;
  /** Whether somebody has looked at the picture to compare with. */
  hasSeen = true;
  isModelThere = true;
  downloads = 0;
  waiting = 0;

  constructor(private readonly isEnabled = true) {}

  async install(page: Page) {
    await page.route("**/api/words/pieces", (route) => {
      const { text } = route.request().postDataJSON();
      return this.known.has(text)
        ? route.fulfill({ status: 204 })
        : route.fulfill({
            contentType: "application/octet-stream",
            // two pieces, and the one that fills up the rest
            body: Buffer.from(
              Float32Array.from([1, 0, 0, 0, 1, 0, 0, 0, -1]).buffer,
            ),
          });
    });
    await page.route("**/api/words/model", (route) =>
      route.fulfill({ json: WORD_MODEL }),
    );
    await page.route("**/browser_models/words.onnx*", (route) => {
      this.downloads += 1;
      return this.isModelThere
        ? route.fulfill({
            contentType: "application/octet-stream",
            body: SUM_MODEL,
          })
        : route.fulfill({ status: 404 });
    });
    await page.route("**/api/words", (route) => {
      const words = route.request().postDataJSON();
      this.given.push(words);
      this.known.add(words.text);
      return route.fulfill({ json: { success: true } });
    });
    await page.route("**/api/picture_search", (route) =>
      route.fulfill({
        json: {
          ...{ enabled: this.isEnabled, available: true, done: 1200 },
          ...{ waiting: this.waiting, active: [], lent: 0 },
        } satisfies PictureSearchState,
      }),
    );
    await page.route(/\/api\/events\/search\?/, (route) => {
      const asked = new URL(route.request().url()).searchParams;
      this.searches.push(asked);

      if (this.forgetsThem) {
        this.known.clear();
        this.forgetsThem = false;
      }

      const query = asked.get("query");
      const isReady = query ? this.known.has(query) : this.hasSeen;
      return isReady
        ? route.fulfill({ json: this.results })
        : route.fulfill({
            status: 409,
            json: { success: false, message: "Not yet" },
          });
    });
  }
}

/** Open the page on which to search. */
async function openExplore(
  app: FrigateApp,
  server: SearchServer,
  address = "/explore",
  setup: Omit<Setup, "mock"> = {},
) {
  await openPage(app, address, {
    settings: { picture_search: { enabled: true } },
    ...setup,
    mock: (page) => server.install(page),
  });
}

async function searchFor(page: Page, words: string) {
  const field = page.getByPlaceholder("Search, like “red car”");
  await field.fill(words);
  await field.press("Enter");
}

const resultsOf = (page: Page) => page.locator("[data-start]");

test.describe("Search by words — on the Explore page @high @mobile", () => {
  test("gets the words ready first, then finds what fits", async ({
    frigateApp,
  }) => {
    const { page } = frigateApp;
    const server = new SearchServer();
    await openExplore(frigateApp, server);
    await searchFor(page, "red pickup");
    await expect(resultsOf(page)).toHaveCount(2);

    // two pieces, and what fills up the other two
    expect(server.given).toHaveLength(1);
    expect(server.given[0]).toMatchObject({ text: "red pickup", kind: KIND });
    expect(unpack(server.given[0].numbers)).toEqual([64, 64, -127]);
    expect(server.searches.map((asked) => asked.get("query"))).toEqual([
      "red pickup",
    ]);

    // the other one was found by its picture
    await expect(
      page.getByRole("button", { name: "These words are in its description" }),
    ).toHaveCount(1);

    // the second time, the server knows them already
    await openExplore(frigateApp, server);
    await searchFor(page, "red pickup");
    await expect(resultsOf(page)).toHaveCount(2);
    expect(server.given).toHaveLength(1);
    expect(server.downloads).toBe(1);
  });

  test("hurries with pictures while somebody searches", async ({
    frigateApp,
  }) => {
    test.skip(frigateApp.isMobile, "Phones don't look at pictures");
    const { page } = frigateApp;
    const looks = async (address: string) => {
      const work = new WorkServer<Meanings>(
        "picture_search/next",
        "picture_search/*/answer",
      );
      const server = new SearchServer();
      server.known.add("dog");
      await openPage(frigateApp, address, {
        config: { enabled: true, save: false },
        settings: { picture_search: { enabled: true } },
        mock: async (page) => {
          await server.install(page);
          await work.install(page);
          await page.route("**/api/pictures/model", (route) =>
            route.fulfill({ json: MODEL }),
          );
          await page.route("**/assets/picture.worker*.js", (route) =>
            route.fulfill({
              contentType: "text/javascript",
              // it claims to have taken four seconds
              body: `self.onmessage = ({ data: { number } }) => self.postMessage(
                { number, response: { result: [null], runTime: 4000 } }
              );`,
            }),
          );
        },
      });
      const album = packAlbum("any", [Buffer.from("a picture")]);
      await work.next(album);
      await expect.poll(() => work.results).toHaveLength(1);
      await page.evaluate(
        () => new Promise((resolve) => setTimeout(resolve, 3000)),
      );
      return work.requests.length;
    };

    expect(await looks("/explore?query=dog")).toBe(2);
    expect(await looks("/explore")).toBe(1);
  });

  test("viewers can search, too", async ({ frigateApp }) => {
    const server = new SearchServer();
    await openExplore(frigateApp, server, "/explore", { isViewer: true });
    await searchFor(frigateApp.page, "dog");
    await expect(resultsOf(frigateApp.page)).toHaveCount(2);
  });

  test("says that nothing fits, and what may still come", async ({
    frigateApp,
  }) => {
    const { page } = frigateApp;
    const server = new SearchServer();
    server.results = [];
    server.waiting = 1340;
    await openExplore(frigateApp, server);
    await searchFor(page, "a fox");
    await expect(page.getByText("Nothing fits “a fox”")).toBeVisible();
    await expect(
      page.getByText("1,340 pictures haven't been looked at yet."),
    ).toBeVisible();
    await expect(
      page.getByRole("link", { name: "See who does that" }),
    ).toHaveAttribute("href", "/settings?page=globalPictureSearch");
  });

  test("says what's wrong, and tries again", async ({ frigateApp }) => {
    const { page } = frigateApp;
    const server = new SearchServer();
    server.isModelThere = false;
    await openExplore(frigateApp, server);
    await searchFor(page, "red pickup");
    const problem = page.getByText("This device couldn't get your words ready");
    await expect(problem).toBeVisible();
    expect(server.searches).toHaveLength(0);

    server.isModelThere = true;
    await page.getByRole("button", { name: "Retry" }).click();
    await expect(resultsOf(page)).toHaveCount(2);
    await expect(problem).toHaveCount(0);
  });

  test("gets words ready again that the server has forgotten", async ({
    frigateApp,
  }) => {
    const { page } = frigateApp;
    const server = new SearchServer();
    await openExplore(frigateApp, server);
    server.known.add("red pickup");
    server.forgetsThem = true;
    await searchFor(page, "red pickup");
    await expect(resultsOf(page)).toHaveCount(2);
    expect(server.given).toHaveLength(1);
    expect(server.searches).toHaveLength(2);
  });

  test("tells if nobody has looked at the picture to compare with", async ({
    frigateApp,
  }) => {
    const { page } = frigateApp;
    const server = new SearchServer();
    server.hasSeen = false;
    const address = `/explore?search_type=similarity&event_id=${EVENT.id}`;
    await openExplore(frigateApp, server, address);
    await expect(
      page.getByText("Nobody has looked at this picture yet"),
    ).toBeVisible();
    expect(server.given).toHaveLength(0);

    server.hasSeen = true;
    await openExplore(frigateApp, server, address);
    await expect(resultsOf(page)).toHaveCount(2);
    expect(server.searches.at(-1)!.get("event_id")).toBe(EVENT.id);
  });

  test("tells admins where to turn it on", async ({ frigateApp }) => {
    const { page } = frigateApp;
    const off = { settings: { picture_search: { enabled: false } } };
    const link = page.getByRole("link", { name: "Turn it on" });
    await openExplore(frigateApp, new SearchServer(false), "/explore", off);
    await page
      .locator("#pageRoot")
      .getByRole("button", { name: "Settings", exact: true })
      .click();
    await expect(link).toHaveAttribute(
      "href",
      "/settings?page=globalPictureSearch",
    );
  });
});
