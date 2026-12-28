/**
 * Going over recordings again to find what live detection has missed: the card on the
 * Detection tab of the System page, and the work that the device does for it.
 */
import { readFileSync } from "node:fs";
import type { Page, Route } from "@playwright/test";
import { test, expect } from "../fixtures/frigate-test";
import {
  BROKEN_WORKER,
  chipOf,
  openPage,
  PROGRESS,
} from "../helpers/device-detection";
import type { SecondLookProgress } from "../../src/types/stats";

const TAB = "/system#detection";

const OFF_ON_PHONES = "This device only checks recordings when you tell it to.";
const DAMAGED = Buffer.from([0]);
/** A camera that keeps nothing else. */
const ONLY_DETECTED = {
  record: { continuous: { days: 0 }, motion: { days: 0 } },
};

/** Not every browser that runs the tests can decode what cameras record. */
const DECODER = `
  window.EncodedVideoChunk = class {
    constructor(chunk) {
      Object.assign(this, chunk);
    }
  };
  window.VideoDecoder = class {
    static async isConfigSupported({ codec }) {
      return { supported: codec.startsWith("avc1") };
    }
    constructor({ output }) {
      this.output = output;
      this.state = "unconfigured";
    }
    configure({ codec, description }) {
      if (codec !== "avc1.4d401f" || String(description) !== "1,2,3") {
        throw new TypeError("Not what the server said");
      }
      this.state = "configured";
    }
    decode({ type, data, timestamp }) {
      if (type !== "key" || data[0] === 0) {
        throw new DOMException("Damaged", "DataError");
      }
      const picture = new OffscreenCanvas(640, 360);
      picture.getContext("2d").fillRect(0, 0, 640, 360);
      this.output(new VideoFrame(picture, { timestamp }));
    }
    async flush() {}
    close() {
      this.state = "closed";
    }
  };
`;

type Picture = { data: Buffer; looks: number[][] };

/** A few pictures from two recordings, see frigate/second_look/package.py. */
function pack(id: string, pictures: Picture[]): Buffer {
  const header = Buffer.from(
    JSON.stringify({
      id,
      camera: "front_door",
      min_score: 0.4,
      recordings: 2,
      codec: "avc1.4d401f",
      description: Buffer.from([1, 2, 3]).toString("base64"),
      width: 640,
      height: 360,
      pictures: pictures.map(({ data, looks }, i) => ({
        time: 1700000000 + i,
        size: data.length,
        looks,
      })),
    }),
  );
  const length = Buffer.alloc(4);
  length.writeUInt32LE(header.length);
  return Buffer.concat([length, header, ...pictures.map(({ data }) => data)]);
}

/** Plays frigate/second_look/jobs.py. */
class FakeServer {
  progress: SecondLookProgress | null = PROGRESS;
  /** What devices have asked for. */
  requests: { page: string }[] = [];
  results: { id: string; page: string; pictures: unknown[] }[] = [];
  private readonly answers: (Buffer | string | number)[] = [];
  private readonly waiting: Route[] = [];

  async install(page: Page) {
    await page.route("**/api/second_look", (route) =>
      this.progress
        ? route.fulfill({ json: this.progress })
        : route.fulfill({ status: 500 }),
    );
    await page.route("**/api/second_look/next", async (route) => {
      this.requests.push(route.request().postDataJSON());
      this.waiting.push(route);
      await this.answer();
    });
    await page.route("**/api/second_look/*/results", async (route) => {
      const id = route.request().url().split("/").at(-2)!;
      this.results.push({ id, ...route.request().postDataJSON() });
      await route.fulfill({ json: { success: true, found: 0 } });
    });
    await page.addInitScript({ content: DECODER });
  }

  /**
   * Answer whoever asks next: with recordings, with why there's nothing to do, or with
   * an error. Until then, they wait.
   */
  async next(answer: Buffer | string | number) {
    this.answers.push(answer);
    await this.answer();
  }

  private async answer() {
    while (this.answers.length > 0 && this.waiting.length > 0) {
      const answer = this.answers.shift()!;
      const route = this.waiting.shift()!;

      if (Buffer.isBuffer(answer)) {
        await route.fulfill({
          body: answer,
          contentType: "application/octet-stream",
        });
      } else if (typeof answer === "string") {
        await route.fulfill({ status: 204, headers: { "x-reason": answer } });
      } else {
        await route.fulfill({ status: answer });
      }
    }
  }
}

const WHOLE = [0, 0, 1, 1];
const RIGHT_HALF = [0.5, 0, 1, 1];
const PACKAGE = pack("any", [
  { data: Buffer.from("a picture"), looks: [WHOLE] },
]);

test.describe("System — second look at recordings @medium @mobile", () => {
  test("shows what was found, and reports it", async ({ frigateApp }) => {
    const { page, isMobile } = frigateApp;
    const server = new FakeServer();
    await openPage(frigateApp, TAB, { mock: (page) => server.install(page) });

    if (isMobile) {
      // phones may have a small battery, or pay for the data
      await expect(page.getByText(OFF_ON_PHONES)).toBeVisible();
      expect(server.requests).toHaveLength(0);
    } else {
      await expect(page.getByText("Getting ready…")).toBeVisible();
      await expect.poll(() => server.requests).toHaveLength(1);
    }

    await page.getByRole("button", { name: "Check now" }).click();
    await expect
      .poll(() => server.requests)
      .toEqual([{ page: expect.any(String), kind: "gpu", codecs: ["avc1"] }]);
    await server.next(
      pack("first", [
        { data: DAMAGED, looks: [WHOLE] },
        { data: Buffer.from("a picture"), looks: [WHOLE, RIGHT_HALF] },
      ]),
    );

    await expect(
      page.getByText("At full speed, as long as this page stays open."),
    ).toBeVisible();
    // the same person in the whole picture, and somebody else from close up
    await expect(page.getByTestId("second-look-object")).toHaveCount(2);
    await expect(
      page.getByRole("img", { name: "This device is checking recordings." }),
    ).toBeVisible();
    await expect(page.locator("figcaption")).toContainText("Front Door");
    await expect(page.locator("figcaption time")).toContainText("Nov 14");

    await expect
      .poll(() => server.results)
      .toEqual([
        {
          id: "first",
          page: server.requests[0].page,
          pictures: [
            null,
            [
              [["person", 0.9123, 0.1, 0.2, 0.3, 0.6]],
              [["person", 0.9123, 0.55, 0.2, 0.65, 0.6]],
            ],
          ],
        },
      ]);
    // it goes on
    await expect.poll(() => server.requests).toHaveLength(2);
    await expect(page.getByText(/About \d+ minutes? left/)).toBeVisible();
  });

  test("ends when it's told to", async ({ frigateApp }) => {
    const { page, isMobile } = frigateApp;
    const server = new FakeServer();
    await openPage(frigateApp, TAB, { mock: (page) => server.install(page) });

    await page.getByRole("button", { name: "Check now" }).click();
    await expect.poll(() => server.requests).toHaveLength(1);

    if (isMobile) {
      await page.getByRole("button", { name: "Stop" }).click();
      await expect(page.getByText(OFF_ON_PHONES)).toBeVisible();
      return;
    }

    // computers with time to spare go on with it, but slowly
    await server.next(PACKAGE);
    await expect.poll(() => server.requests).toHaveLength(2);
    await page.getByRole("button", { name: "Slow down" }).click();
    await expect(
      page.getByText("This device checks along the way"),
    ).toBeVisible();

    // nothing goes on without detection
    const failed = page.waitForEvent("requestfailed", (request) =>
      request.url().endsWith("/second_look/next"),
    );
    await chipOf(page).click();
    await page.getByRole("switch").first().click();
    await failed;
    await page.keyboard.press("Escape");
    await expect(
      page.getByText("Detection is turned off on this device."),
    ).toBeVisible();

    await page.getByRole("button", { name: "Turn on" }).click();
    await expect.poll(() => server.requests).toHaveLength(3);
  });

  for (const [reason, text, canRetry] of [
    ["codec", "This browser can't open what's left", false],
    ["gpu", "What's left needs a device with a GPU.", false],
    ["unfit", "This device misses too much", false],
    ["done", "Nothing to check right now.", false],
    ["missing", "The recordings can't be read at the moment.", true],
    [500, "The server doesn't answer.", true],
  ] as const) {
    test(`tells why there's nothing to do (${reason})`, async ({
      frigateApp,
    }) => {
      const { page } = frigateApp;
      const server = new FakeServer();
      await openPage(frigateApp, TAB, { mock: (page) => server.install(page) });

      await page.getByRole("button", { name: "Check now" }).click();
      await server.next(reason);
      await expect(page.getByRole("status").getByText(text)).toBeVisible();
      await expect(page.getByRole("button", { name: "Try again" })).toHaveCount(
        canRetry ? 1 : 0,
      );
    });
  }

  test("asks again when it's told to", async ({ frigateApp }) => {
    const { page } = frigateApp;
    const server = new FakeServer();
    await openPage(frigateApp, TAB, { mock: (page) => server.install(page) });

    await page.getByRole("button", { name: "Check now" }).click();
    await server.next(500);
    await page.getByRole("button", { name: "Try again" }).click();
    await expect.poll(() => server.requests).toHaveLength(2);
    await server.next(PACKAGE);
    await expect(page.getByTestId("second-look-object")).toHaveCount(1);
  });

  test("tells what's wrong with this device", async ({ frigateApp }) => {
    const { page } = frigateApp;
    const server = new FakeServer();
    await openPage(frigateApp, TAB, {
      worker: BROKEN_WORKER,
      mock: async (page) => {
        await server.install(page);
        await page.addInitScript(() => {
          // phones don't start before that
          localStorage.setItem("browser-detection", "on");
        });
      },
    });

    await expect(async () => {
      const start = page.getByRole("button", { name: "Check now" });
      await start.click({ timeout: 100 }).catch(() => undefined);
      await expect(
        page.getByText("This browser couldn't run the detection."),
      ).toBeVisible({ timeout: 500 });
    }).toPass();
    await expect(page.getByRole("button", { name: "Try again" })).toBeVisible();
    expect(server.requests).toHaveLength(0);
  });

  test("tells how far it has got", async ({ frigateApp }) => {
    const { page } = frigateApp;
    const server = new FakeServer();
    await openPage(frigateApp, TAB, {
      mock: (page) => server.install(page),
      cameras: { front_door: ONLY_DETECTED, backyard: ONLY_DETECTED },
    });

    await expect(page.getByTestId("second-look-done")).toHaveText("1,240");
    await expect(
      page.getByText("of 2,000 recordings with motion are checked"),
    ).toBeVisible();
    await expect(
      page.getByText("3 objects were missed live and are saved now."),
    ).toBeVisible();
    await expect(page.getByText("1,200 of 1,500")).toBeVisible();
    await expect(page.getByText("40 of 500")).toBeVisible();
    await expect(
      page.getByText(
        "Front Door and Backyard only keep recordings of what was detected.",
      ),
    ).toBeVisible();

    await page
      .getByRole("link", { name: "Settings for the second look" })
      .click();
    await expect(page).toHaveURL(/\/settings/);
  });

  test("says so if there's nothing to go over", async ({ frigateApp }) => {
    const { page } = frigateApp;
    const server = new FakeServer();
    server.progress = {
      ...PROGRESS,
      cameras: { front_door: { done: 1500, total: 1500 } },
    };
    await openPage(frigateApp, TAB, { mock: (page) => server.install(page) });
    await expect(page.getByText("Everything is checked.")).toBeVisible();
    await expect(page.getByRole("button", { name: "Check now" })).toHaveCount(
      0,
    );

    // the page asks every few seconds
    server.progress = { ...PROGRESS, cameras: {} };
    await expect(
      page.getByText("There are no recordings with motion to check."),
    ).toBeVisible({ timeout: 10_000 });
    server.progress = { ...PROGRESS, enabled: false };
    await expect(
      page.getByText("Turned off in the settings. With it, recordings"),
    ).toBeVisible({ timeout: 10_000 });
  });

  test("works without devices as well", async ({ frigateApp }) => {
    const { page } = frigateApp;
    const server = new FakeServer();
    server.progress = { ...PROGRESS, devices_enabled: false };
    await openPage(frigateApp, TAB, {
      config: { enabled: false, save: true },
      models: null,
      mock: (page) => server.install(page),
    });

    await expect(
      page
        .getByRole("status")
        .filter({ hasText: "Viewing devices don't help" }),
    ).toBeVisible();
    await expect(page.getByRole("button", { name: "Check now" })).toHaveCount(
      0,
    );
    await expect(page.getByTestId("second-look-done")).toHaveText("1,240");
    expect(server.requests).toHaveLength(0);

    // the other one belongs to another card
    await page
      .getByRole("link", { name: "Settings for viewing devices" })
      .last()
      .click();
    await expect(page).toHaveURL(/page=systemBrowserDetection/);
  });

  test("leaves a note at what it has found", async ({ frigateApp }) => {
    const { page } = frigateApp;
    const [event] = JSON.parse(
      readFileSync("e2e/fixtures/mock-data/events.json", "utf-8"),
    );
    await openPage(frigateApp, `/explore?event_id=${event.id}`, {
      mock: (page) =>
        page.route(/\/api\/events\?/, (route) =>
          route.fulfill({
            json: [
              { ...event, data: { ...event.data, found_by: "second_look" } },
            ],
          }),
        ),
    });

    await page.locator("[data-start]").first().click();
    await expect(
      page.getByText("A second look at the recording."),
    ).toBeVisible();
  });

  test("says so if the server doesn't answer", async ({ frigateApp }) => {
    const { page } = frigateApp;
    const server = new FakeServer();
    server.progress = null;
    await openPage(frigateApp, TAB, { mock: (page) => server.install(page) });
    await expect(
      page.getByText("The server doesn't tell how far this has got."),
    ).toBeVisible();
  });
});
