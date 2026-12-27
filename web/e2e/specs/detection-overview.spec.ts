/**
 * Who looks for objects in the pictures: the Detection tab of the System page, and
 * the settings that let viewing devices do it.
 */
import { readFileSync } from "node:fs";
import type { Page } from "@playwright/test";
import { test, expect, type FrigateApp } from "../fixtures/frigate-test";
import { blockedDetector } from "../fixtures/mock-data/notices";
import { statsFactory } from "../fixtures/mock-data/stats";
import { openPage, PROGRESS } from "../helpers/device-detection";
import type { DetectionWorkers, HelpingDevice } from "../../src/types/stats";

const TAB = "/system#detection";

const CONFIG_SCHEMA = JSON.parse(
  readFileSync("e2e/fixtures/mock-data/config-schema.json", "utf-8"),
);

const PHONE: HelpingDevice = {
  id: 1,
  page: "phone",
  user: "alex",
  kind: "gpu",
  vendor: "apple",
  browser: "Safari",
  system: "iOS",
  connected_at: 0,
  status: "ready",
  rate: 60,
  answers: 1234,
  misses: 0,
  work_time: 8.4,
  answer_time: 31,
};

const FIND = {
  id: "1700000000.0-missed",
  camera: "front_door",
  label: "person",
  start_time: Date.now() / 1000 - 3700,
  end_time: Date.now() / 1000 - 3600,
  has_snapshot: true,
  has_clip: true,
  zones: [],
};

async function mockWorkers(page: Page, answer: () => DetectionWorkers) {
  await page.route("**/api/browser_detection/devices", (route) =>
    route.fulfill({ json: answer() }),
  );
}

async function mockHistory(page: Page, points: number) {
  await page.route("**/api/stats/history**", (route) =>
    route.fulfill({
      json: Array.from({ length: points }, (_, i) => ({
        ...statsFactory({ detection_fps: 40 - i }),
        device_detection_fps: 5 * i,
        service: { last_updated: Date.now() / 1000 - (points - i) * 15 },
      })),
    }),
  );
}

/** Only what devices have found, and not what the other mocks return for events. */
async function mockFinds(page: Page, events: object[]) {
  await page.route(/\/api\/events\?.*found_by=device/, (route) =>
    route.fulfill({ json: events }),
  );
}

test.describe("System — detection tab @medium @mobile", () => {
  test("tells who does how much of the work", async ({ frigateApp }) => {
    const { page, isMobile } = frigateApp;
    const hub = await openPage(frigateApp, TAB, {
      mock: async (page) => {
        await mockHistory(page, 6);
        await mockFinds(page, []);
      },
    });
    await mockWorkers(page, () => ({
      server_rate: 20,
      devices: [
        PHONE,
        {
          ...PHONE,
          id: 2,
          // the page tells the server which one it is
          page: String(hub.messages[0]?.page),
          vendor: "nvidia",
          browser: "Chrome",
          system: "Windows",
          rate: 0,
          answers: 0,
          work_time: null,
          status: "measuring",
        },
      ],
    }));

    if (!isMobile) {
      // phones only help while they show a live view
      await expect.poll(() => hub.messages.length).toBeGreaterThan(0);
    }

    await expect(page.getByTestId("total-rate")).toHaveText(
      "80pictures a second are searched for objects",
    );
    await expect(
      page.getByText("Viewing devices take over 75% of the work."),
    ).toBeVisible();

    const workers = page.getByTestId("detection-worker");
    await expect(workers).toHaveCount(3);
    await expect(workers.nth(0)).toContainText("Safari on iOS");
    await expect(workers.nth(0)).toContainText("alex");
    await expect(workers.nth(0)).toContainText(
      "Apple GPU · 8.4 ms each · 1,234 pictures so far",
    );
    await expect(workers.nth(0)).toContainText("60/s");
    await expect(workers.nth(1).getByText("This device")).toHaveCount(
      isMobile ? 0 : 1,
    );
    await expect(workers.nth(1)).toContainText("Just joined.");
    await expect(workers.nth(2)).toContainText("Server");
    await expect(workers.nth(2)).toContainText("cpu, 76 ms each");
    await expect(workers.nth(2)).toContainText("20/s");
  });

  test("shows shares even if there's little to do", async ({ frigateApp }) => {
    const { page } = frigateApp;
    await openPage(frigateApp, TAB, {
      mock: (page) =>
        mockWorkers(page, () => ({
          server_rate: 0.1,
          devices: [{ ...PHONE, rate: 0.3 }],
        })),
    });

    await expect(page.getByTestId("total-rate")).toHaveText(/^0\.4pictures/);
    const bar = page.getByTestId("work-split");
    const width = async (part = bar) => (await part.boundingBox())!.width;
    const device = bar.locator("div").first();
    await expect
      .poll(async () => (await width(device)) / (await width()))
      .toBeCloseTo(0.75, 1);
    await expect
      .poll(
        async () => (await width(bar.locator("div").last())) / (await width()),
      )
      .toBeCloseTo(0.25, 1);
  });

  test("tells what's wrong with a device", async ({ frigateApp }) => {
    const { page } = frigateApp;
    const statuses = {
      slow: "Too slow at the moment.",
      doubted: "it saw something else than the server",
      lost: "Doesn't answer.",
      watching: "Only tells the server what it sees in the live view.",
    } as const;
    await openPage(frigateApp, TAB, {
      mock: (page) =>
        mockWorkers(page, () => ({
          server_rate: 0,
          devices: Object.keys(statuses).map((status, id) => ({
            ...PHONE,
            id,
            rate: 0,
            status: status as keyof typeof statuses,
          })),
        })),
    });

    const workers = page.getByTestId("detection-worker");

    for (const [i, text] of Object.values(statuses).entries()) {
      await expect(workers.nth(i)).toContainText(text);
    }

    await expect(page.getByTestId("total-rate")).toHaveText(/^0pictures/);
    await expect(
      page.getByText("Nothing moves, so there's nothing to look at."),
    ).toBeVisible();
  });

  for (const [name, save, text] of [
    ["nobody helps", true, "No other device helps at the moment."],
    ["helping is turned off", false, "that's turned off in the settings"],
  ] as const) {
    test(`explains why the server works alone if ${name}`, async ({
      frigateApp,
    }) => {
      const { page } = frigateApp;
      await openPage(frigateApp, TAB, {
        config: { enabled: true, save },
        mock: async (page) => {
          await mockHistory(page, 1);
          await mockFinds(page, []);
          await mockWorkers(page, () => ({ server_rate: 12, devices: [] }));
        },
      });

      await expect(page.getByText("The server does all of it.")).toBeVisible();
      await expect(page.getByText(text)).toBeVisible();
      // the first two points take half a minute
      await expect(
        page.getByText("This fills up in the first minute after a start."),
      ).toBeVisible();
      await expect(page.getByText("Nothing in the last 7 days.")).toBeVisible();

      await page
        .getByRole("link", { name: "Settings for viewing devices" })
        .click();
      await expect(page).toHaveURL(/\/settings/);
    });
  }

  test("tells that the server leaves it to others", async ({ frigateApp }) => {
    const { page } = frigateApp;
    let devices: HelpingDevice[] = [];
    await openPage(frigateApp, TAB, {
      config: { enabled: true, save: true, on_server: false },
      mock: async (page) => {
        await mockHistory(page, 6);
        await mockFinds(page, []);
        await mockWorkers(page, () => ({ server_rate: 0, devices }));
      },
    });

    await expect(page.getByTestId("total-rate")).toHaveText(/^0pictures/);
    await expect(page.getByText("Nobody detects at the moment.")).toBeVisible();
    // there may well be something to look at
    await expect(page.getByText("Nothing moves")).toHaveCount(0);
    await expect(page.getByTestId("detection-worker")).toHaveCount(0);

    devices = [PHONE];
    await expect(
      page.getByText("The server doesn't detect itself"),
    ).toBeVisible();
    await expect(page.getByText("Nobody detects")).toHaveCount(0);
    await expect(page.getByTestId("detection-worker")).toHaveCount(1);
  });

  test("says so if local mode keeps the pictures from the detector", async ({
    frigateApp,
  }) => {
    const { page } = frigateApp;
    const detector = "zmq:tcp://gpu.example.com:5555";
    await openPage(frigateApp, TAB, {
      mock: async (page) => {
        await mockWorkers(page, () => ({ server_rate: 0, devices: [] }));
        await page.route("**/api/notices", (route) =>
          route.fulfill({ json: [blockedDetector(detector)] }),
        );
      },
    });

    const trouble = page.getByTestId("trouble");
    await expect(trouble).toContainText(
      `Detector ${detector} isn't in your network, so it gets no pictures while local mode is on.`,
    );
    await expect(page.getByTestId("total-rate")).toHaveText(/^0pictures/);
    // there may well be something to look at
    await expect(page.getByText("Nothing moves")).toHaveCount(0);
    await expect(page.getByText("No other device helps")).toHaveCount(0);

    await trouble.getByRole("link", { name: "Local mode" }).click();
    await expect(page).toHaveURL(/\/settings/);
  });

  test("says so if the server doesn't answer", async ({ frigateApp }) => {
    const { page } = frigateApp;
    await openPage(frigateApp, TAB, {
      mock: (page) =>
        page.route("**/api/browser_detection/devices", (route) =>
          route.fulfill({ status: 500 }),
        ),
    });

    await expect(
      page.getByText("The server doesn't tell who is detecting."),
    ).toBeVisible();
  });

  test("shows the last minutes and what only devices have found", async ({
    frigateApp,
  }) => {
    const { page } = frigateApp;
    await openPage(frigateApp, TAB, {
      mock: async (page) => {
        await mockHistory(page, 6);
        await mockWorkers(page, () => ({ server_rate: 1, devices: [] }));
        await mockFinds(page, [
          { ...FIND, data: { found_by: "device" } },
          {
            ...FIND,
            id: "1700000001.0-later",
            camera: "backyard",
            data: { found_by: "second_look" },
          },
        ]);
      },
    });

    await expect(page.locator(".apexcharts-line-series")).toBeVisible();
    // the latest values
    await expect(
      page.getByText("viewing devices", { exact: true }),
    ).toBeVisible();
    await expect(page.getByText("25/s", { exact: true })).toBeVisible();
    await expect(page.getByText("35/s", { exact: true })).toBeVisible();

    const find = page.getByRole("link", { name: /Person.*Front Door.*1h/s });
    await expect(
      find.getByLabel("Found live by a viewing device"),
    ).toBeVisible();
    await expect(find).toHaveAttribute(
      "href",
      /\/explore\?event_id=1700000000.0-missed$/,
    );
    await expect(find.getByRole("presentation")).toHaveAttribute(
      "src",
      /snapshot\.jpg\?crop=1&bbox=1/,
    );
    await expect(
      page
        .getByRole("link", { name: /Person.*Backyard.*1h/s })
        .getByLabel("Found in a recording on a second look"),
    ).toBeVisible();
  });

  test("tells who is busy with recordings", async ({ frigateApp }) => {
    const { page } = frigateApp;
    await openPage(frigateApp, TAB, {
      mock: async (page) => {
        await mockWorkers(page, () => ({
          server_rate: 0,
          devices: [
            PHONE,
            { ...PHONE, id: 2, page: "computer", status: "slow" },
            { ...PHONE, id: 3, page: "tablet" },
          ],
        }));
        await page.route("**/api/second_look", (route) =>
          route.fulfill({
            json: {
              ...PROGRESS,
              active: [
                { page: "phone", camera: "backyard" },
                { page: "computer", camera: "front_door" },
              ].map((job) => ({ ...job, start_time: 0, end_time: 20 })),
            },
          }),
        );
      },
    });

    const workers = page.getByTestId("detection-worker");
    await expect(workers.nth(0)).toContainText(
      "Also checks recordings of Backyard.",
    );
    await expect(workers.nth(1)).toContainText(
      "Busy with recordings of Front Door.",
    );
    await expect(workers.nth(2)).not.toContainText("recordings");
  });
});

test.describe("Settings — who detects @medium @mobile", () => {
  for (const [section, label, changes] of [
    [
      "BrowserDetection",
      "Save what they find",
      { browser_detection: { save: false } },
    ],
    ["SecondLook", "Take a second look", { second_look: { enabled: false } }],
  ] as const) {
    test(`"${label}" can be changed, for all cameras at once`, async ({
      frigateApp,
    }) => {
      const { page } = frigateApp;
      let saved: unknown = null;
      await openPage(frigateApp, `/settings?page=system${section}`, {
        mock: async (page) => {
          await page.route("**/api/config/set", async (route) => {
            saved = route.request().postDataJSON();
            await route.fulfill({ json: { success: true } });
          });
          await page.route("**/api/config/schema.json", (route) =>
            route.fulfill({ json: CONFIG_SCHEMA }),
          );
        },
      });

      const save = page.getByRole("switch", { name: label });
      await expect(save).toBeChecked();
      // no camera has a setting of its own for this
      await expect(page.getByText(/^Overridden in/)).toHaveCount(0);

      await save.click();
      await page.getByRole("button", { name: "Save", exact: true }).click();

      await expect
        .poll(() => saved)
        .toMatchObject({ requires_restart: 0, config_data: changes });
    });
  }

  /** Turn off "Detect on the server, too", on a page with these settings. */
  async function turnOffServer(
    frigateApp: FrigateApp,
    config: Record<string, unknown>,
  ) {
    const { page } = frigateApp;
    const requests: unknown[] = [];
    await openPage(frigateApp, "/settings?page=systemBrowserDetection", {
      settings: config,
      mock: async (page) => {
        await page.route("**/api/config/set", async (route) => {
          requests.push(route.request().postDataJSON());
          await route.fulfill({ json: { success: true } });
        });
        await page.route("**/api/config/schema.json", (route) =>
          route.fulfill({ json: CONFIG_SCHEMA }),
        );
      },
    });

    const onServer = page.getByRole("switch", {
      name: "Detect on the server, too",
    });
    await expect(onServer).toBeChecked();
    await expect(page.getByText("nobody detects either")).toHaveCount(0);
    await onServer.click();
    return requests;
  }

  test("the server can leave it to others, after a restart", async ({
    frigateApp,
  }) => {
    const { page } = frigateApp;

    const requests = await turnOffServer(frigateApp, {});

    // there's no GPU for the time when nobody watches
    await expect(
      page.getByText("While nobody watches, nobody detects either."),
    ).toBeVisible();
    await page.getByRole("button", { name: "Save", exact: true }).click();
    await expect
      .poll(() => requests[0])
      .toMatchObject({
        requires_restart: 1,
        config_data: { browser_detection: { on_server: false } },
      });
  });

  test("tells what is missing to find everything later", async ({
    frigateApp,
  }) => {
    const { page } = frigateApp;
    const kept = {
      enabled: true,
      enabled_in_config: true,
      continuous: { days: 0 },
      motion: { days: 1 },
    };

    await turnOffServer(frigateApp, {
      modal: { enabled: true, recordings: true },
      semantic_search: { enabled: true },
      cameras: {
        front_door: { record: kept },
        backyard: { record: kept },
        garage: { record: { ...kept, motion: { days: 0 } } },
      },
    });

    await expect(page.getByText("Some cameras don't record")).toBeVisible();
    await expect(
      page.getByText("The server still runs other AI"),
    ).toBeVisible();
    await expect(page.getByText("nobody detects either")).toHaveCount(0);
  });
});
