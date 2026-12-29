/**
 * The second look at recordings on a GPU at Kaggle: what the Detection tab of the
 * System page tells about it, and its settings.
 */
import { readFileSync } from "node:fs";
import type { Page, Route } from "@playwright/test";
import { test, expect, type FrigateApp } from "../fixtures/frigate-test";
import { openPage, PROGRESS } from "../helpers/device-detection";
import type { KaggleState } from "../../src/types/stats";

const TAB = "/system#detection";
const SETTINGS = "/settings?page=systemSecondLook";
const DATASET = "somebody/second-look-1";

const READY: KaggleState = {
  ...PROGRESS.kaggle,
  enabled: true,
  is_ready: true,
  // 2 AM, wherever the test runs
  next_start: new Date(2030, 0, 2, 2).getTime() / 1000,
};
const RUN: NonNullable<KaggleState["run"]> = {
  step: "upload",
  started_at: new Date(2030, 0, 2, 2, 5).getTime() / 1000,
  recordings: 1312,
  pictures: 3204,
  size: 125 * 1024 * 1024,
  max_size: 500 * 1024 * 1024,
  dataset: null,
  script: null,
};
const REPORT: NonNullable<KaggleState["report"]> = {
  finished_at: new Date(2030, 0, 2, 2, 45).getTime() / 1000,
  recordings: 312,
  found: 4,
  gpu_time: 530,
  problem: null,
  message: "",
  was_stopped: false,
};

const CONFIG_SCHEMA = JSON.parse(
  readFileSync("e2e/fixtures/mock-data/config-schema.json", "utf-8"),
);

/** Plays frigate/second_look/kaggle.py. */
class FakeRunner {
  requests: string[] = [];

  constructor(public state: KaggleState) {}

  async install(page: Page) {
    await page.route("**/api/second_look", (route) =>
      route.fulfill({
        json: { ...PROGRESS, devices_enabled: false, kaggle: this.state },
      }),
    );
    await page.route("**/api/second_look/kaggle/*", async (route) => {
      const action = route.request().url().split("/").at(-1)!;
      this.requests.push(action);

      if (action === "start" && this.state.run) {
        await route.fulfill({
          status: 409,
          json: { success: false, message: "Kaggle is busy already." },
        });
        return;
      }

      this.state = {
        ...this.state,
        [action === "start" ? "is_starting" : "is_stopping"]: true,
      };
      await route.fulfill({ json: { success: true } });
    });
  }
}

function kaggleOf(page: Page) {
  return page
    .locator("section")
    .filter({ has: page.getByRole("heading", { name: "Kaggle" }) })
    .last();
}

test.describe("System — second look at Kaggle @medium @mobile", () => {
  test("offers it to those who don't use it", async ({ frigateApp }) => {
    const { page } = frigateApp;
    const runner = new FakeRunner(PROGRESS.kaggle);
    await openPage(frigateApp, TAB, { mock: (page) => runner.install(page) });

    const kaggle = kaggleOf(page);
    await expect(kaggle.getByRole("status")).toContainText(
      "A free GPU in the cloud can check recordings at night",
    );
    await expect(kaggle.getByRole("button")).toHaveCount(0);
    await kaggle.getByRole("link", { name: "Set up" }).click();
    await expect(page).toHaveURL(/page=systemSecondLook/);
  });

  test("starts when it's told to, and stops again", async ({ frigateApp }) => {
    const { page } = frigateApp;
    const runner = new FakeRunner(READY);
    await openPage(frigateApp, TAB, { mock: (page) => runner.install(page) });

    const kaggle = kaggleOf(page);
    const status = kaggle.getByRole("status");
    await expect(status).toHaveText("The next run starts at 2:00 AM.");
    await kaggle.getByRole("button", { name: "Start now" }).click();
    await expect(status).toHaveText("Starting…");
    await expect(
      kaggle.getByRole("button", { name: "Start now" }),
    ).toBeDisabled();

    runner.state = { ...READY, next_start: null, run: RUN };
    await expect(status).toHaveText(
      "Uploading pictures from 1,312 recordings, 125 of at most 500 MB so far. This run started at 2:05 AM.",
      { timeout: 10_000 },
    );
    await expect(kaggle.locator("[aria-current=step]")).toHaveText("Upload");
    await expect(kaggle.getByRole("listitem")).toHaveText([
      "Upload",
      "Get ready",
      "Look",
      "Save",
    ]);

    await kaggle.getByRole("button", { name: "Stop" }).click();
    await expect(status).toHaveText(
      "Stopping, and deleting what was uploaded…",
    );
    await expect(kaggle.getByRole("button", { name: "Stop" })).toBeDisabled();
    expect(runner.requests).toEqual(["start", "stop"]);
  });

  test("tells if it can't be started", async ({ frigateApp }) => {
    const { page } = frigateApp;
    const runner = new FakeRunner(READY);
    await openPage(frigateApp, TAB, { mock: (page) => runner.install(page) });

    const start = kaggleOf(page).getByRole("button", { name: "Start now" });
    await expect(start).toBeVisible();
    // somebody else was faster
    runner.state = { ...READY, run: RUN };
    await start.click();

    await expect(page.getByText("Kaggle is busy already.")).toBeVisible();
    await expect(
      kaggleOf(page).getByRole("button", { name: "Stop" }),
    ).toBeEnabled();
  });

  test("lets people watch", async ({ frigateApp }) => {
    const { page } = frigateApp;
    const runner = new FakeRunner({
      ...READY,
      run: { ...RUN, step: "look", dataset: DATASET, script: DATASET },
    });
    await openPage(frigateApp, TAB, { mock: (page) => runner.install(page) });

    const kaggle = kaggleOf(page);
    await expect(kaggle.getByRole("status")).toContainText(
      "A large model looks at 3,204 pictures from 1,312 recordings.",
    );
    await expect(kaggle.locator("[aria-current=step]")).toHaveText("Look");
    await expect(
      kaggle.getByRole("link", { name: "Watch it at kaggle.com" }),
    ).toHaveAttribute("href", `https://www.kaggle.com/code/${DATASET}`);
  });

  for (const [name, report, text] of [
    [
      "finds",
      {},
      "Found 4 objects that were missed live, in 312 recordings. That took 9 minutes on the GPU.",
    ],
    [
      "no finds",
      { found: 0 },
      "Checked 312 recordings, and nothing was missed. That took 9 minutes on the GPU.",
    ],
    [
      "nothing to do",
      { found: 0, recordings: 0, gpu_time: 0 },
      "Everything was checked already.",
    ],
    [
      "an interruption",
      { found: 0, was_stopped: true, gpu_time: 0 },
      "Stopped before it was done.",
    ],
  ] as const) {
    test(`reports ${name}`, async ({ frigateApp }) => {
      const { page } = frigateApp;
      const runner = new FakeRunner({
        ...READY,
        report: { ...REPORT, ...report },
      });
      await openPage(frigateApp, TAB, { mock: (page) => runner.install(page) });

      await expect(
        kaggleOf(page).getByText(`Jan 2, 2:45 AM: ${text}`),
      ).toBeVisible();
    });
  }

  for (const [problem, message, text] of [
    ["login", "", "Kaggle doesn't accept the token."],
    ["unverified", "", "a verified phone number"],
    ["offline", "No connection", "The server couldn't reach Kaggle."],
    ["quota", "", "There's no GPU time left this week."],
    ["refused", "The title is in use", "Kaggle refused, for this reason:"],
    ["failed", "Out of memory", "The run broke off, so nothing was saved."],
    ["unfit", "", "The large model overlooked too much"],
    ["late", "", "Kaggle took too long, so the run was given up."],
  ] as const) {
    test(`says what to do about problems (${problem})`, async ({
      frigateApp,
    }) => {
      const { page } = frigateApp;
      const runner = new FakeRunner({
        ...READY,
        report: { ...REPORT, found: 0, problem, message },
      });
      await openPage(frigateApp, TAB, { mock: (page) => runner.install(page) });

      const kaggle = kaggleOf(page);
      await expect(kaggle).toContainText(text);
      await expect(kaggle).toContainText(message);
      await expect(
        kaggle.getByRole("button", { name: "Try again" }),
      ).toBeEnabled();
      const links = kaggle.getByRole("link");

      if (problem === "login") {
        await expect(links).toHaveAttribute("href", SETTINGS);
      } else if (problem === "unverified") {
        await expect(links).toHaveAttribute(
          "href",
          "https://www.kaggle.com/settings",
        );
      } else {
        await expect(links).toHaveCount(0);
      }
    });
  }

  test("tells what is left at Kaggle", async ({ frigateApp }) => {
    const { page } = frigateApp;
    const runner = new FakeRunner({ ...READY, leftovers: [DATASET] });
    await openPage(frigateApp, TAB, { mock: (page) => runner.install(page) });

    const kaggle = kaggleOf(page);
    await expect(kaggle).toContainText(
      "Kaggle still has a private dataset with pictures that couldn't be deleted yet: second-look-1. The server tries again every hour.",
    );
    await expect(
      kaggle.getByRole("link", { name: "second-look-1" }),
    ).toHaveAttribute("href", `https://www.kaggle.com/datasets/${DATASET}`);

    // nobody must miss that, even if everything is turned off
    await page.route("**/api/second_look", (route) =>
      route.fulfill({
        json: {
          ...PROGRESS,
          enabled: false,
          kaggle: { ...READY, leftovers: [DATASET, "somebody/another"] },
        },
      }),
    );
    await expect(
      page.getByText(
        "Kaggle still has 2 private datasets with pictures that couldn't be deleted yet: second-look-1 and another.",
      ),
    ).toBeVisible({ timeout: 10_000 });
  });

  test("respects local mode", async ({ frigateApp }) => {
    const { page } = frigateApp;
    const runner = new FakeRunner({
      ...READY,
      is_ready: false,
      run: { ...RUN, step: "look", dataset: DATASET },
    });
    await openPage(frigateApp, TAB, {
      isLocal: true,
      mock: (page) => runner.install(page),
    });

    const kaggle = kaggleOf(page);
    await expect(kaggle.getByRole("status")).toHaveText(
      "Local mode is on, so there's no contact with Kaggle.",
    );
    await expect(kaggle).toContainText(
      "The server can only delete it once local mode is off.",
    );
    await expect(kaggle.getByRole("button")).toHaveCount(0);

    // nobody needs to know about it then
    runner.state = PROGRESS.kaggle;
    await expect(kaggle).toHaveCount(0, { timeout: 10_000 });
  });
});

test.describe("Settings — second look at Kaggle @medium @mobile", () => {
  /** Opens the settings, and collects what gets saved. */
  async function openSettings(
    app: FrigateApp,
    test: (route: Route) => Promise<void>,
    isLocal = false,
  ) {
    const saved: unknown[] = [];
    await openPage(app, SETTINGS, {
      isLocal,
      mock: async (page) => {
        await page.route("**/api/second_look/kaggle/test", test);
        await page.route("**/api/config/schema.json", (route) =>
          route.fulfill({ json: CONFIG_SCHEMA }),
        );
        await page.route("**/api/config/set", async (route) => {
          saved.push(route.request().postDataJSON());
          await route.fulfill({ json: { success: true } });
        });
      },
    });
    return saved;
  }

  const answerWith = (json: object) => (route: Route) =>
    route.fulfill({ json });

  test("can be set up and tested before it's saved", async ({ frigateApp }) => {
    const { page } = frigateApp;
    const tokens: unknown[] = [];
    const saved = await openSettings(frigateApp, async (route) => {
      tokens.push(route.request().postDataJSON());
      await route.fulfill({
        json: {
          success: true,
          user: "somebody",
          quota: { left: 27.53, total: 30, renewed_at: 0 },
        },
      });
    });

    // everything else only matters after that
    await expect(page.getByLabel("Start hour")).toHaveCount(0);
    await page.getByRole("switch", { name: "Use Kaggle at night" }).click();
    const token = page.getByLabel("API token");
    const test = page.getByRole("button", { name: "Test", exact: true });
    await expect(test).toBeDisabled();
    await expect(
      page.getByRole("link", { name: "Get a token at kaggle.com" }),
    ).toHaveAttribute("href", "https://www.kaggle.com/settings/api");

    await token.fill("a token");
    await test.click();
    const result = page.getByText(
      "This works, with the account of somebody. 27.5 of 30 GPU hours are left this week.",
    );
    await expect(result).toBeVisible();
    expect(tokens).toEqual([{ token: "a token" }]);
    // that's only known about the other one
    await token.fill("another token");
    await expect(result).toHaveCount(0);

    await page.getByLabel("Start hour").click();
    await expect(page.getByRole("option")).toHaveCount(24);
    await page.getByRole("option", { name: "11:00 PM" }).click();
    await page.getByLabel("Upload limit (MB)").fill("5");
    await expect(page.getByText("Must be at least 10").last()).toBeVisible();
    await page.getByLabel("Upload limit (MB)").fill("250");
    await page.getByRole("button", { name: "Save", exact: true }).click();

    await expect
      .poll(() => saved)
      .toEqual([
        expect.objectContaining({
          requires_restart: 0,
          config_data: {
            second_look: {
              kaggle: {
                enabled: true,
                token: "another token",
                start_hour: 23,
                max_upload: 250,
              },
            },
          },
        }),
      ]);
  });

  for (const [problem, message, text] of [
    ["login", "", "Kaggle doesn't accept this token."],
    ["variable", "There is none", "The server doesn't know this variable."],
    ["offline", "No connection", "The server can't reach Kaggle."],
    ["refused", "Not today", "Kaggle doesn't want to answer."],
  ] as const) {
    test(`tells why the token doesn't work (${problem})`, async ({
      frigateApp,
    }) => {
      const { page } = frigateApp;
      await openSettings(
        frigateApp,
        answerWith({ success: false, problem, message }),
      );

      await page.getByRole("switch", { name: "Use Kaggle at night" }).click();
      await page.getByLabel("API token").fill("a token");
      await page.getByRole("button", { name: "Test", exact: true }).click();
      const result = page.getByRole("status").filter({ hasText: text });
      await expect(result).toBeVisible();
      await expect(result).toContainText(message);
    });
  }

  test("tells if the server doesn't answer", async ({ frigateApp }) => {
    const { page } = frigateApp;
    await openSettings(frigateApp, (route) => route.fulfill({ status: 500 }));

    await page.getByRole("switch", { name: "Use Kaggle at night" }).click();
    await page.getByLabel("API token").fill("a token");
    await page.getByRole("button", { name: "Test", exact: true }).click();
    await expect(
      page.getByText("The server doesn't answer.", { exact: true }).last(),
    ).toBeVisible();
  });

  test("respects local mode", async ({ frigateApp }) => {
    const { page } = frigateApp;
    await openSettings(frigateApp, answerWith({}), true);

    await page.getByRole("switch", { name: "Use Kaggle at night" }).click();
    await page.getByLabel("API token").fill("a token");
    await expect(
      page.getByText("Local mode is on, so there's no contact with Kaggle."),
    ).toBeVisible();
    await expect(
      page.getByRole("button", { name: "Test", exact: true }),
    ).toBeDisabled();
  });
});
