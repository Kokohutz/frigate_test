/**
 * Searching by words in the settings -- MEDIUM tier.
 *
 * One switch. Below it, the page tells who looks at the pictures and how far that is.
 */

import { readFileSync } from "node:fs";
import type { Page } from "@playwright/test";
import { expect, type FrigateApp, test } from "../../fixtures/frigate-test";
import { openPage } from "../../helpers/device-detection";
import type { PictureSearchState } from "../../../src/types/pictureSearch";

const CONFIG_SCHEMA = JSON.parse(
  readFileSync("e2e/fixtures/mock-data/config-schema.json", "utf-8"),
);

/** Open the page, whose server notes what gets saved. */
async function openSettings(
  app: FrigateApp,
  state: Partial<PictureSearchState> = {},
  settings: Record<string, unknown> = {},
  isOn = true,
) {
  const saved: unknown[] = [];
  await openPage(app, "/settings?page=globalPictureSearch", {
    config: { enabled: true, save: true },
    settings: { picture_search: { enabled: isOn }, ...settings },
    mock: async (page: Page) => {
      await page.route("**/api/config/schema.json", (route) =>
        route.fulfill({ json: CONFIG_SCHEMA }),
      );
      await page.route("**/api/config/raw_paths", (route) =>
        route.fulfill({ json: {} }),
      );
      await page.route("**/api/picture_search", (route) =>
        route.fulfill({
          json: {
            ...{ enabled: isOn, available: true, waiting: 0, done: 0 },
            ...{ active: [], lent: 0, ...state },
          } satisfies PictureSearchState,
        }),
      );
      await page.route("**/api/config/set", (route) => {
        saved.push(route.request().postDataJSON());
        return route.fulfill({ json: { success: true } });
      });
    },
  });
  await expect(switchOf(app.page)).toBeVisible();
  return saved;
}

const switchOf = (page: Page) =>
  page.getByRole("switch", { name: "Search by words" });

/** Everything that the page says below the switch. */
const notesOf = (page: Page) =>
  page.getByRole("list").filter({ hasText: /Search in Explore|doesn't have/ });

test.describe("searching by words in the settings @medium @mobile", () => {
  test("can be turned on", async ({ frigateApp }) => {
    const { page } = frigateApp;
    const saved = await openSettings(frigateApp, {}, {}, false);
    await expect(notesOf(page)).toHaveCount(0);
    // it's the same for all cameras
    await expect(page.getByText(/Overridden/)).toHaveCount(0);
    await switchOf(page).click();
    await page.getByRole("button", { name: "Save", exact: true }).click();
    await expect.poll(() => saved.length).toBe(1);
    expect(saved[0]).toMatchObject({
      requires_restart: 0,
      config_data: { picture_search: { enabled: true } },
    });
  });

  test("tells how far it is, and who's at work", async ({ frigateApp }) => {
    const { page } = frigateApp;
    const notes = notesOf(page);
    await openSettings(frigateApp);
    await expect(notes).toContainText("No picture can be found by words yet.");

    await openSettings(frigateApp, {
      ...{ done: 1, waiting: 1, active: ["a", "b"], lent: 32 },
    });
    await expect(notes).toContainText(
      "1 picture can be found by words. 1 more still waits to be looked at.",
    );
    await expect(notes).toContainText("2 other devices and a GPU at Modal");

    await openSettings(frigateApp, { done: 12_500, waiting: 3400 });
    await expect(notes).toContainText(
      "12,500 pictures can be found by words. 3,400 more still wait",
    );
    await expect(notes.getByText("don't help with this")).toHaveCount(
      frigateApp.isMobile ? 1 : 0,
    );
    await expect(
      notes.getByRole("link", { name: "Search in Explore" }),
    ).toHaveAttribute("href", "/explore");
  });

  test("tells what happens while nobody is there", async ({ frigateApp }) => {
    const { page } = frigateApp;
    const letModal = notesOf(page).getByRole("link", {
      name: "Let Modal look at them",
    });
    await openSettings(frigateApp);
    await expect(notesOf(page)).toContainText("new pictures wait until");
    await expect(letModal).toHaveAttribute(
      "href",
      "/settings?page=systemModal",
    );

    const modal = { enabled: true, recordings: true };
    await openSettings(frigateApp, {}, { modal });
    await expect(notesOf(page)).toContainText("Modal looks at new pictures");
    await expect(letModal).toHaveCount(0);

    // it never gets anything then
    await openSettings(frigateApp, {}, { modal, local_mode: true });
    await expect(notesOf(page)).toContainText("new pictures wait until");
    await expect(letModal).toHaveCount(0);
  });

  test("tells that the model is missing", async ({ frigateApp }) => {
    await openSettings(frigateApp, { available: false });
    await expect(notesOf(frigateApp.page)).toHaveText(
      "This installation doesn't have what's needed to search by words.",
    );
  });
});
