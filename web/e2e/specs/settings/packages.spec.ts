/**
 * Packages in the settings -- MEDIUM tier.
 *
 * One switch, for all cameras or for one. Below it, the page tells who compares the
 * pictures, and what's missing.
 */

import { readFileSync } from "node:fs";
import { dirname, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import type { Page } from "@playwright/test";
import { test, expect, type FrigateApp } from "../../fixtures/frigate-test";
import { openPage } from "../../helpers/device-detection";
import { MessageServer } from "../../helpers/messages";
import type { PackagesState } from "../../../src/types/packages";

const __dirname = dirname(fileURLToPath(import.meta.url));
const CONFIG_SCHEMA = JSON.parse(
  readFileSync(
    resolve(__dirname, "../../fixtures/mock-data/config-schema.json"),
    "utf-8",
  ),
);
const NAMES = ["front_door", "backyard", "garage"];

type Setup = {
  state?: Partial<PackagesState>;
  /** Whose settings to open, or else those of all cameras. */
  camera?: string;
  isOn?: boolean;
  /** Of all cameras. */
  cameras?: Record<string, unknown>;
  /** Of the whole config. */
  settings?: Record<string, unknown>;
};

/** Open the page, whose server notes what gets saved. */
async function openPackages(
  app: FrigateApp,
  { state = {}, camera, isOn = true, cameras = {}, settings = {} }: Setup = {},
) {
  const saved: unknown[] = [];
  const packages = { enabled: isOn };
  const address = camera
    ? `/settings?page=cameraPackages&camera=${camera}`
    : "/settings?page=globalPackages";
  await openPage(app, address, {
    config: { enabled: true, save: true },
    cameras: Object.fromEntries(
      NAMES.map((name) => [
        name,
        {
          packages,
          detect: { enabled: true },
          objects: { track: ["person"] },
          ...cameras,
        },
      ]),
    ),
    settings: { packages, ...settings },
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
      await page.route("**/api/packages", (route) =>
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
    app.page.getByRole("switch", { name: "Notice packages" }),
  ).toBeVisible();
  return saved;
}

/** Everything that the page says below the switch. */
const notesOf = (page: Page) =>
  page.getByRole("list").filter({ hasText: /Show what was|doesn't have/ });

test.describe("packages in the settings @medium @mobile", () => {
  test("can be turned on for all cameras", async ({ frigateApp }) => {
    const { page } = frigateApp;
    const saved = await openPackages(frigateApp, { isOn: false });
    await expect(notesOf(page)).toHaveCount(0);
    await page.getByRole("switch", { name: "Notice packages" }).click();
    await expect(notesOf(page)).toBeVisible();
    await page.getByRole("button", { name: "Save", exact: true }).click();
    await expect.poll(() => saved.length).toBe(1);
    expect(saved[0]).toMatchObject({
      requires_restart: 0,
      // every camera without settings of its own hears about it at once
      update_topic: "config/cameras/*/packages",
      config_data: { packages: { enabled: true } },
    });
  });

  test("can be turned off for one camera", async ({ frigateApp }) => {
    const { page } = frigateApp;
    const saved = await openPackages(frigateApp, { camera: "front_door" });
    // the rest is the same for all cameras
    await expect(notesOf(page)).toHaveText("Show what was left and taken");
    await page.getByRole("switch", { name: "Notice packages" }).click();
    await page.getByRole("button", { name: "Save", exact: true }).click();
    await expect.poll(() => saved.length).toBe(1);
    expect(saved[0]).toMatchObject({
      update_topic: "config/cameras/front_door/packages",
      config_data: {
        cameras: { front_door: { packages: { enabled: false } } },
      },
    });
  });

  test("leads to what was found", async ({ frigateApp }) => {
    const { page } = frigateApp;
    const link = page.getByRole("link", { name: "Show what was left" });
    const labels = "/explore?labels=package_left%2Cpackage_taken";
    await openPackages(frigateApp);
    await expect(link).toHaveAttribute("href", labels);
    await openPackages(frigateApp, { camera: "garage" });
    await expect(link).toHaveAttribute("href", `${labels}&cameras=garage`);
  });

  test("tells how far it is, and who's at work", async ({ frigateApp }) => {
    const { page } = frigateApp;
    await openPackages(frigateApp, {
      state: { active: ["a", "b"], lent: 1, waiting: 12 },
    });
    await expect(notesOf(page)).toContainText("12 visits still wait");
    await expect(notesOf(page)).toContainText(
      "2 other devices and a GPU at Modal",
    );

    await openPackages(frigateApp);
    await expect(notesOf(page)).toContainText("Every visit is checked.");
    const onPhones = notesOf(page).getByText("don't help with this");
    await expect(onPhones).toHaveCount(frigateApp.isMobile ? 1 : 0);
  });

  test("tells what happens while nobody is there", async ({ frigateApp }) => {
    const { page } = frigateApp;
    const letModal = notesOf(page).getByRole("link", {
      name: "Let Modal check them",
    });
    await openPackages(frigateApp);
    await expect(notesOf(page)).toContainText("wait for up to 3 days");
    await expect(letModal).toHaveAttribute(
      "href",
      "/settings?page=systemModal",
    );

    const modal = { enabled: true, recordings: true };
    await openPackages(frigateApp, { settings: { modal } });
    await expect(notesOf(page)).toContainText("Modal checks them together");
    await expect(letModal).toHaveCount(0);

    // it never gets anything then
    await openPackages(frigateApp, { settings: { modal, local_mode: true } });
    await expect(notesOf(page)).toContainText("wait for up to 3 days");
    await expect(letModal).toHaveCount(0);
  });

  test("says what's missing at the cameras", async ({ frigateApp }) => {
    const { page } = frigateApp;
    const noPeople = page.getByText("This camera doesn't look for people");
    const noRecordings = page.getByText("This camera doesn't record");
    await openPackages(frigateApp, { camera: "garage" });
    await expect(notesOf(page)).toBeVisible();
    await expect(noPeople).toHaveCount(0);

    const cameras = {
      objects: { track: ["car"] },
      record: { enabled: false },
    };
    await openPackages(frigateApp, { camera: "garage", cameras });
    await expect(noPeople).toBeVisible();
    await expect(noRecordings).toBeVisible();

    await openPackages(frigateApp, { cameras });
    await expect(notesOf(page)).toContainText("No camera looks for people yet");
    await expect(
      page.getByRole("link", { name: "Choose what to look for" }),
    ).toHaveAttribute("href", "/settings?page=globalObjects");
  });

  test("tells that the model is missing", async ({ frigateApp }) => {
    const { page } = frigateApp;
    await openPackages(frigateApp, { state: { available: false } });
    await expect(notesOf(page)).toHaveText(
      "This installation doesn't have what's needed to notice packages.",
    );
  });

  test("makes a rule for messages", async ({ frigateApp }) => {
    const { page } = frigateApp;
    await openPackages(frigateApp);
    const packages = { enabled: true };
    await new MessageServer(
      {},
      {
        packages,
        cameras: { front_door: { detect: { enabled: true }, packages } },
      },
    ).install(page);
    // the address of the open page doesn't tell any more which one it is
    await frigateApp.goto("/settings?page=globalPackages");
    await page
      .getByRole("button", { name: "Tell me when one is left or taken" })
      .click();
    const dialog = page.getByRole("dialog");
    await expect(dialog.getByText("In the last 7 days")).toBeVisible();
    await expect(dialog.getByText("Package left or taken")).toBeVisible();
  });
});
