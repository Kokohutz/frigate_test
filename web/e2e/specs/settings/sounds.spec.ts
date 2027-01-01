/**
 * Sounds -- MEDIUM tier.
 *
 * What the devices that show the app and Modal listen for. Above the list, the page tells
 * which cameras send sound at all, and who listens to it: without either, all the
 * switches wouldn't change anything.
 */

import { readFileSync } from "node:fs";
import { dirname, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import type { Page } from "@playwright/test";
import { test, expect, type FrigateApp } from "../../fixtures/frigate-test";
import { openPage } from "../../helpers/device-detection";
import type { SoundsState } from "../../../src/types/sounds";

const __dirname = dirname(fileURLToPath(import.meta.url));
const CONFIG_SCHEMA = JSON.parse(
  readFileSync(
    resolve(__dirname, "../../fixtures/mock-data/config-schema.json"),
    "utf-8",
  ),
);

const DEFAULTS = [
  "fire_alarm",
  "co_alarm",
  "shatter",
  "siren",
  "car_alarm",
  "crying",
  "bark",
];
const STATE: SoundsState = {
  enabled: true,
  available: true,
  waiting: 0,
  active: [],
  lent: 0,
  microphones: { front_door: true, backyard: true, garage: true },
};

type Setup = {
  state?: Partial<SoundsState>;
  /** Whose settings to open, or else those of all cameras. */
  camera?: string;
  listen?: string[];
  /** Of the whole config. */
  settings?: Record<string, unknown>;
  /** Whether the devices that show the app may help at all. */
  mayHelp?: boolean;
};

/** Open the page, whose server notes what gets saved. */
async function openSounds(
  app: FrigateApp,
  {
    state = {},
    camera,
    listen = DEFAULTS,
    settings = {},
    mayHelp = true,
  }: Setup = {},
) {
  const saved: unknown[] = [];
  const sounds = { enabled: true, listen };
  await openPage(
    app,
    camera
      ? `/settings?page=cameraSounds&camera=${camera}`
      : "/settings?page=globalSounds",
    {
      config: { enabled: mayHelp, save: true },
      cameras: Object.fromEntries(
        ["front_door", "backyard", "garage"].map((name) => [name, { sounds }]),
      ),
      settings: { sounds, ...settings },
      mock: async (page: Page) => {
        await page.route("**/api/config/schema.json", (route) =>
          route.fulfill({ json: CONFIG_SCHEMA }),
        );
        await page.route("**/api/config/raw_paths", (route) =>
          route.fulfill({ json: {} }),
        );
        await page.route("**/api/sounds", (route) =>
          route.fulfill({ json: { ...STATE, ...state } }),
        );
        await page.route("**/api/config/set", (route) => {
          saved.push(route.request().postDataJSON());
          return route.fulfill({ json: { success: true } });
        });
      },
    },
  );
  await expect(
    app.page.getByRole("switch", { name: "Recognize sounds" }),
  ).toBeVisible();
  return saved;
}

/** Everything that the page says about who listens, in one line. */
const listenersOf = (page: Page) =>
  page.getByRole("list").filter({ hasText: /sends? (no )?sound/ });

test.describe("sounds — what to listen for @medium @mobile", () => {
  test("everything that the server knows can be picked", async ({
    frigateApp,
  }) => {
    await openSounds(frigateApp);
    const switches = frigateApp.page.locator("fieldset").getByRole("switch");
    const known: string[] = CONFIG_SCHEMA.$defs.SoundEnum.enum;
    await expect(switches).toHaveCount(known.length);
    await expect(
      frigateApp.page
        .locator("fieldset")
        .getByRole("switch", { checked: true }),
    ).toHaveCount(DEFAULTS.length);

    for (const name of ["Smoke Alarm", "Breaking Glass", "Barking Dog"]) {
      await expect(
        frigateApp.page.getByRole("switch", { name, exact: true }),
      ).toBeChecked();
    }

    // whoever picks them shouldn't rely on them
    await expect(
      frigateApp.page.getByText("Often missed", { exact: true }),
    ).toHaveCount(2);
  });

  test("saves what was picked, for all cameras", async ({ frigateApp }) => {
    const { page } = frigateApp;
    const saved = await openSounds(frigateApp);
    await page.getByText("Doorbell", { exact: true }).click();
    await page.getByText("Siren", { exact: true }).click();
    await page.getByRole("button", { name: "Save", exact: true }).click();
    await expect.poll(() => saved.length).toBe(1);
    expect(saved[0]).toMatchObject({
      requires_restart: 0,
      // every camera without settings of its own hears about it at once
      update_topic: "config/cameras/*/sounds",
      config_data: {
        sounds: {
          listen: [
            "fire_alarm",
            "co_alarm",
            "shatter",
            "car_alarm",
            "crying",
            "bark",
            "doorbell",
          ],
        },
      },
    });
  });

  test("turning something off and on again changes nothing", async ({
    frigateApp,
  }) => {
    const { page } = frigateApp;
    await openSounds(frigateApp);
    const save = page.getByRole("button", { name: "Save", exact: true });
    const siren = page.getByRole("switch", { name: "Siren", exact: true });
    await expect(save).toBeDisabled();
    await siren.click();
    await expect(save).toBeEnabled();
    await siren.click();
    await expect(siren).toBeChecked();
    await expect(save).toBeDisabled();
  });

  test("a camera can listen for something else", async ({ frigateApp }) => {
    const { page } = frigateApp;
    const saved = await openSounds(frigateApp, { camera: "front_door" });
    await expect(listenersOf(page)).toHaveText("This camera sends sound.");
    await page.getByText("Meowing Cat", { exact: true }).click();
    await page.getByRole("button", { name: "Save", exact: true }).click();
    await expect.poll(() => saved.length).toBe(1);
    expect(saved[0]).toMatchObject({
      update_topic: "config/cameras/front_door/sounds",
      config_data: {
        cameras: { front_door: { sounds: { listen: [...DEFAULTS, "meow"] } } },
      },
    });
  });

  test("nothing sticks out on small screens", async ({ frigateApp }) => {
    const { page } = frigateApp;
    await openSounds(frigateApp, { state: { microphones: {} } });

    for (const width of [320, 768, 1024]) {
      await page.setViewportSize({ width, height: 800 });
      await expect(
        page.getByRole("switch", { name: "Talking", exact: true }),
      ).toBeAttached();
      expect(
        await page
          .locator("fieldset")
          .evaluateAll((all) =>
            all.every((group) => group.scrollWidth <= group.clientWidth),
          ),
      ).toBe(true);
    }
  });
});

test.describe("sounds — who listens, and to what @medium @mobile", () => {
  test("names the cameras that send no sound", async ({ frigateApp }) => {
    const { page } = frigateApp;
    await openSounds(frigateApp, {
      state: {
        microphones: { front_door: true, backyard: false, garage: true },
      },
    });
    await expect(listenersOf(page)).toContainText(
      "2 of 3 cameras send sound. None comes from Backyard.",
    );
    await expect(
      listenersOf(page).getByRole("link", { name: "What to do about it" }),
    ).toHaveAttribute("href", /guides\/sounds#not-heard$/);
  });

  test("says so if all cameras do, or none", async ({ frigateApp }) => {
    const { page } = frigateApp;
    await openSounds(frigateApp);
    await expect(listenersOf(page)).toContainText("All 3 cameras send sound.");

    await openSounds(frigateApp, {
      state: {
        microphones: { front_door: false, backyard: false, garage: null },
      },
    });
    await expect(listenersOf(page)).toContainText(
      "None of your cameras sends sound, so there's nothing to hear.",
    );

    await openSounds(frigateApp, { state: { microphones: {} } });
    await expect(
      page.getByText("Which cameras send sound is known once"),
    ).toBeVisible();
  });

  test("tells what's wrong with a camera", async ({ frigateApp }) => {
    const { page } = frigateApp;
    await openSounds(frigateApp, {
      camera: "backyard",
      state: { microphones: { front_door: true, backyard: false } },
    });
    await expect(listenersOf(page)).toContainText(
      "This camera sends no sound, so there's nothing to hear.",
    );
    // the rest is the same for all cameras
    await expect(page.getByText("While nobody has Frigate open")).toHaveCount(
      0,
    );
  });

  test("tells who listens at the moment", async ({ frigateApp }) => {
    const { page } = frigateApp;
    await openSounds(frigateApp, {
      state: { active: ["a", "b"], lent: 3, waiting: 12 },
    });
    await expect(listenersOf(page)).toContainText(
      frigateApp.isMobile
        ? "Listening at the moment: 2 other devices and Modal. 12 recordings still wait."
        : "Listening at the moment: this device, 2 other devices, and Modal. 12 recordings still wait.",
    );
  });

  test("lets this device listen again", async ({ frigateApp }) => {
    const { page } = frigateApp;
    await page.addInitScript(() => {
      if (!sessionStorage.getItem("is-set")) {
        localStorage.setItem("browser-detection", "off");
        sessionStorage.setItem("is-set", "1");
      }
    });
    await openSounds(frigateApp);
    await expect(
      page.getByText("This device doesn't help, because that's turned off"),
    ).toBeVisible();
    await page.getByRole("button", { name: "Let this device help" }).click();
    await expect(listenersOf(page)).toContainText(
      frigateApp.isMobile
        ? "This device listens while somebody watches live on it."
        : "Listening at the moment: this device.",
    );
  });

  test("tells that open devices may not listen", async ({ frigateApp }) => {
    const { page } = frigateApp;
    await openSounds(frigateApp, { mayHelp: false });
    await expect(
      page.getByText("Open devices don't help, because that's turned off"),
    ).toBeVisible();
    await expect(
      listenersOf(page).getByRole("link", { name: "Settings" }),
    ).toHaveAttribute("href", "/settings?page=systemBrowserDetection");
  });

  test("tells what happens while nobody is there", async ({ frigateApp }) => {
    const { page } = frigateApp;
    await openSounds(frigateApp);
    await expect(listenersOf(page)).toContainText(
      "While nobody has Frigate open, only the beeps of smoke and CO alarms are known right away.",
    );
    await expect(
      listenersOf(page).getByRole("link", { name: "Let Modal listen" }),
    ).toHaveAttribute("href", "/settings?page=systemModal");

    const modal = { enabled: true, sounds: true };
    await openSounds(frigateApp, { settings: { modal } });
    await expect(listenersOf(page)).toContainText("Modal listens to whatever");

    // it never gets anything then
    await openSounds(frigateApp, { settings: { modal, local_mode: true } });
    await expect(listenersOf(page)).toContainText("only the beeps of smoke");
    await expect(
      listenersOf(page).getByRole("link", { name: "Let Modal listen" }),
    ).toHaveCount(0);
  });

  test("tells that the model is missing", async ({ frigateApp }) => {
    await openSounds(frigateApp, { state: { available: false } });
    await expect(listenersOf(frigateApp.page)).toContainText(
      "This installation lacks the model that names sounds.",
    );
  });

  test("says nothing about that once it's off", async ({ frigateApp }) => {
    const { page } = frigateApp;
    await openSounds(frigateApp);
    await expect(listenersOf(page)).toBeVisible();
    await page.getByRole("switch", { name: "Recognize sounds" }).click();
    await expect(listenersOf(page)).toBeHidden();
  });
});

test.describe("sounds — what's an alert @medium @mobile", () => {
  for (const page of ["globalReview", "cameraReview&camera=front_door"]) {
    test(`can be chosen on ${page}, apart from alarms`, async ({
      frigateApp,
    }) => {
      await openSounds(frigateApp, { listen: ["fire_alarm", "bark"] });
      await frigateApp.goto(`/settings?page=${page}`);
      const labels = frigateApp.page
        .locator('[data-field-id="alerts.labels"]')
        .filter({ visible: true })
        .first();
      await frigateApp.page.getByText("Alerts config", { exact: true }).click();
      await expect(labels).toBeVisible();
      await labels.getByRole("button").first().click();
      await expect(
        labels.getByRole("switch", { name: "Barking Dog" }),
      ).not.toBeChecked();
      await expect(
        labels.getByRole("switch", { name: "Smoke Alarm" }),
      ).toHaveCount(0);
      await expect(
        frigateApp.page.getByText("are always alerts when they're heard."),
      ).toBeVisible();
    });
  }

  test("doesn't promise alarms that nobody listens for", async ({
    frigateApp,
  }) => {
    await openSounds(frigateApp, { listen: ["bark"] });
    await frigateApp.goto("/settings?page=globalReview");
    await frigateApp.page.getByText("Alerts config", { exact: true }).click();
    await expect(
      frigateApp.page
        .locator('[data-field-id="alerts.labels"]')
        .filter({ visible: true })
        .first(),
    ).toBeVisible();
    await expect(
      frigateApp.page.getByText("are always alerts when they're heard."),
    ).toHaveCount(0);
  });
});

test.describe("sounds — the server's own way @medium @mobile", () => {
  test("tells what it costs", async ({ frigateApp }) => {
    const { page } = frigateApp;
    await openSounds(frigateApp);
    await frigateApp.goto("/settings?page=globalAudioEvents");
    const enable = page.getByRole("switch", { name: "Enable audio detection" });
    await expect(enable).toBeVisible();
    const cost = page.getByText("This keeps your server busy all day");
    await expect(cost).toHaveCount(0);
    await enable.click();
    await expect(cost).toBeVisible();
  });
});
