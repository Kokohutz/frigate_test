/**
 * License plates in the settings -- MEDIUM tier.
 *
 * One switch, for all cameras or for one. Below it, the page tells who reads the plates
 * and what's missing: without somebody to read them, or without a camera that looks for
 * vehicles, the switch wouldn't change anything.
 */

import { readFileSync } from "node:fs";
import { dirname, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import type { Page } from "@playwright/test";
import { test, expect, type FrigateApp } from "../../fixtures/frigate-test";
import { openPage } from "../../helpers/device-detection";
import type { PlatesState } from "../../../src/types/plates";

const __dirname = dirname(fileURLToPath(import.meta.url));
const CONFIG_SCHEMA = JSON.parse(
  readFileSync(
    resolve(__dirname, "../../fixtures/mock-data/config-schema.json"),
    "utf-8",
  ),
);
const NAMES = ["front_door", "backyard", "garage"];

type Setup = {
  state?: Partial<PlatesState>;
  /** Whose settings to open, or else those of all cameras. */
  camera?: string;
  isOn?: boolean;
  /** Which cameras look for cars. */
  withCars?: string[];
  /** Of the whole config. */
  settings?: Record<string, unknown>;
  address?: string;
};

/** Open the page, whose server notes what gets saved. */
async function openPlates(
  app: FrigateApp,
  {
    state = {},
    camera,
    isOn = true,
    withCars = NAMES,
    settings = {},
    address = camera
      ? `/settings?page=cameraPlates&camera=${camera}`
      : "/settings?page=globalPlates",
  }: Setup = {},
) {
  const saved: unknown[] = [];
  const plates = { enabled: isOn };
  await openPage(app, address, {
    config: { enabled: true, save: true },
    cameras: Object.fromEntries(
      NAMES.map((name) => [
        name,
        {
          plates,
          detect: { enabled: true },
          objects: {
            track: withCars.includes(name) ? ["person", "car"] : ["person"],
          },
        },
      ]),
    ),
    settings: {
      plates,
      models: [{ labelmap: { 0: "person", 2: "car", 7: "truck" } }],
      ...settings,
    },
    mock: async (page: Page) => {
      await page.route("**/api/config/schema.json", (route) =>
        route.fulfill({ json: CONFIG_SCHEMA }),
      );
      await page.route("**/api/config/raw_paths", (route) =>
        route.fulfill({ json: {} }),
      );
      await page.route("**/api/builder/settings", (route) =>
        route.fulfill({ json: { shared: {}, cameras: {} } }),
      );
      await page.route("**/api/plates", (route) =>
        route.fulfill({
          json: {
            ...{ enabled: isOn, available: true, waiting: 0, active: [] },
            ...{ lent: 0, ...state },
          },
        }),
      );
      await page.route("**/api/config/set", (route) => {
        saved.push(route.request().postDataJSON());
        return route.fulfill({ json: { success: true } });
      });
    },
  });
  await expect(
    app.page.getByRole("switch", { name: /^(Read license plates|Enable LPR)/ }),
  ).toBeVisible();
  return saved;
}

/** Everything that the page says below the switch. */
const notesOf = (page: Page) =>
  page.getByRole("list").filter({ hasText: /Show the plates|doesn't have/ });

test.describe("license plates in the settings @medium @mobile", () => {
  test("can be turned on for all cameras", async ({ frigateApp }) => {
    const { page } = frigateApp;
    const saved = await openPlates(frigateApp, { isOn: false });
    await expect(notesOf(page)).toHaveCount(0);
    await page.getByRole("switch", { name: "Read license plates" }).click();
    await expect(notesOf(page)).toBeVisible();
    await page.getByRole("button", { name: "Save", exact: true }).click();
    await expect.poll(() => saved.length).toBe(1);
    expect(saved[0]).toMatchObject({
      requires_restart: 0,
      // every camera without settings of its own hears about it at once
      update_topic: "config/cameras/*/plates",
      config_data: { plates: { enabled: true } },
    });
  });

  test("can be turned off for one camera", async ({ frigateApp }) => {
    const { page } = frigateApp;
    const saved = await openPlates(frigateApp, { camera: "front_door" });
    // the rest is the same for all cameras
    await expect(notesOf(page)).toHaveText("Show the plates");
    await page.getByRole("switch", { name: "Read license plates" }).click();
    await page.getByRole("button", { name: "Save", exact: true }).click();
    await expect.poll(() => saved.length).toBe(1);
    expect(saved[0]).toMatchObject({
      update_topic: "config/cameras/front_door/plates",
      config_data: { cameras: { front_door: { plates: { enabled: false } } } },
    });
  });

  test("leads to the plates", async ({ frigateApp }) => {
    const { page } = frigateApp;
    await openPlates(frigateApp);
    await expect(
      page.getByRole("link", { name: "Show the plates" }),
    ).toHaveAttribute("href", "/people?plates");
  });

  test("tells how far it is, and who's at work", async ({ frigateApp }) => {
    const { page } = frigateApp;
    await openPlates(frigateApp, {
      state: { active: ["a", "b"], lent: 1, waiting: 12 },
    });
    await expect(notesOf(page)).toContainText("12 vehicles still wait");
    await expect(notesOf(page)).toContainText(
      "2 other devices and a GPU at Modal",
    );

    await openPlates(frigateApp);
    await expect(notesOf(page)).toContainText(
      "Every vehicle has been looked at.",
    );
  });

  test("tells what happens while nobody is there", async ({ frigateApp }) => {
    const { page } = frigateApp;
    const letModal = notesOf(page).getByRole("link", {
      name: "Let Modal read them",
    });
    await openPlates(frigateApp);
    await expect(notesOf(page)).toContainText("wait for up to 30 days");
    await expect(letModal).toHaveAttribute(
      "href",
      "/settings?page=systemModal",
    );

    const modal = { enabled: true, recordings: true };
    await openPlates(frigateApp, { settings: { modal } });
    await expect(notesOf(page)).toContainText("Modal reads them together");
    await expect(letModal).toHaveCount(0);

    // it never gets anything then
    await openPlates(frigateApp, { settings: { modal, local_mode: true } });
    await expect(notesOf(page)).toContainText("wait for up to 30 days");
    await expect(letModal).toHaveCount(0);
  });

  test("lets cameras look for vehicles if none does", async ({
    frigateApp,
  }) => {
    const { page } = frigateApp;
    const saved = await openPlates(frigateApp, { withCars: [] });
    await expect(notesOf(page)).toContainText("No camera looks for vehicles");
    await page.getByRole("button", { name: "Look for vehicles" }).click();
    await expect.poll(() => saved.length).toBe(1);
    expect(saved[0]).toMatchObject({
      config_data: {
        plates: { enabled: true },
        objects: { track: ["person", "car", "truck"] },
      },
    });
  });

  test("says so at a camera that doesn't look for vehicles", async ({
    frigateApp,
  }) => {
    const { page } = frigateApp;
    const note = page.getByText("This camera doesn't look for vehicles");
    await openPlates(frigateApp, { camera: "backyard", withCars: ["garage"] });
    await expect(note).toBeVisible();
    await page.getByRole("switch", { name: "Read license plates" }).click();
    await expect(note).toHaveCount(0);

    await openPlates(frigateApp, { camera: "garage", withCars: ["garage"] });
    await expect(notesOf(page)).toBeVisible();
    await expect(note).toHaveCount(0);
  });

  test("tells that the models are missing", async ({ frigateApp }) => {
    const { page } = frigateApp;
    await openPlates(frigateApp, { state: { available: false } });
    await expect(notesOf(page)).toHaveText(
      "This installation doesn't have what's needed to read license plates.",
    );
  });

  test("the server's own way tells what it costs", async ({ frigateApp }) => {
    const { page } = frigateApp;
    await openPlates(frigateApp, { address: "/settings?page=integrationLpr" });
    const cost = page.getByText("This keeps your server busy.");
    await expect(cost).toHaveCount(0);
    await page.getByRole("switch", { name: "Enable LPR" }).first().click();
    await expect(cost).toBeVisible();
  });
});
