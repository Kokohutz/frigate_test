/**
 * Windows that are small in one direction: a phone on its side, and a narrow window on a
 * computer. Nothing may be cut off there, stick out or lie on top of something else.
 */
import { readFileSync } from "node:fs";
import { dirname, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import type { Locator, Page } from "@playwright/test";
import { test, expect } from "../fixtures/frigate-test";

const CONFIG_SCHEMA = JSON.parse(
  readFileSync(
    resolve(
      dirname(fileURLToPath(import.meta.url)),
      "../fixtures/mock-data/config-schema.json",
    ),
    "utf-8",
  ),
);

/** Ten people, who have just been seen. */
const LATEST = Array.from({ length: 10 }, (_, i) => ({
  id: `person-${i}`,
  label: "person",
  sub_label: null,
  camera: "front_door",
  start_time: Date.now() / 1000 - 2400 - 60 * i,
  end_time: Date.now() / 1000 - 2390 - 60 * i,
  has_clip: true,
  has_snapshot: true,
  zones: [],
  data: { type: "object" },
  event_count: 10,
}));

/** Whether all of it can be seen in the window. */
async function expectInWindow(page: Page, element: Locator) {
  await expect
    .poll(async () => {
      const box = await element.boundingBox();
      const size = page.viewportSize()!;

      return (
        box &&
        box.x >= 0 &&
        box.y >= 0 &&
        box.x + box.width <= size.width &&
        box.y + box.height <= size.height
      );
    })
    .toBe(true);
}

/** Which of the buttons are outside the window, or have another one on top. */
function lostButtons(page: Page, names: string[]) {
  return page.evaluate((names) => {
    const buttons = names.map((name) => ({
      name,
      element: document.querySelector(`button[aria-label^="${name}"]`),
    }));

    return buttons
      .filter(({ element }) => {
        if (!element) {
          return true;
        }

        const { left, top, width, height } = element.getBoundingClientRect();
        const front = document.elementFromPoint(
          left + width / 2,
          top + height / 2,
        );

        return (
          left < 0 || left + width > innerWidth || !element.contains(front)
        );
      })
      .map(({ name }) => name);
  }, names);
}

test.describe("A narrow window @medium", () => {
  test.beforeEach(async ({ page }) => {
    test.skip(test.info().project.name !== "desktop", "windows of a computer");
    await page.setViewportSize({ width: 520, height: 700 });
  });

  test("the buttons of a camera don't run into each other", async ({
    frigateApp,
  }) => {
    const { page } = frigateApp;
    await frigateApp.goto("/#front_door");
    await expect(page.getByRole("button", { name: "Go back" })).toBeVisible();
    await expect
      .poll(() =>
        lostButtons(page, [
          "Go back",
          "Show historical footage",
          "Show where people",
          "Smooth motion",
        ]),
      )
      .toEqual([]);

    // its settings are longer than the window, and scroll
    await page.getByRole("button", { name: /Front Door Settings/i }).click();
    await expectInWindow(page, page.getByRole("menu"));
  });

  test("the tabs of the system page fade out, and show the chosen one", async ({
    frigateApp,
  }) => {
    const { page } = frigateApp;
    await frigateApp.goto("/system#cameras");
    const tab = page.getByRole("radio", { name: "Select Cameras" });
    await expect(tab).toBeChecked();
    await expect(tab).toBeInViewport({ ratio: 1 });
    // there's more on the left
    await expect(page.locator(".no-scrollbar", { has: tab }).first()).toHaveCSS(
      "mask-image",
      /^linear-gradient\((90deg|to right), rgba\(0, 0, 0, 0\)/,
    );
  });
});

test.describe("A narrow window @medium", () => {
  test("the times of the latest objects don't overlap", async ({
    frigateApp,
  }) => {
    test.skip(frigateApp.isMobile, "phones don't show them");
    const { page } = frigateApp;
    await page.setViewportSize({ width: 520, height: 700 });
    await frigateApp.installDefaults();
    await page.route("**/api/events/explore**", (route) =>
      route.fulfill({ json: LATEST }),
    );
    await frigateApp.goto("/explore");

    const pictures = page.getByAltText("person thumbnail");
    await expect(pictures.filter({ visible: true })).toHaveCount(5);
    const boxes = await page
      .getByText(/ago$/)
      .filter({ visible: true })
      .evaluateAll((times) => times.map((t) => t.getBoundingClientRect()));
    expect(boxes).toHaveLength(5);

    for (const [i, box] of boxes.slice(1).entries()) {
      expect(box.left).toBeGreaterThanOrEqual(boxes[i].right);
    }
  });
});

test.describe("A small phone @medium @mobile", () => {
  test("nothing lies on the first item to review", async ({ frigateApp }) => {
    const { page } = frigateApp;
    await page.setViewportSize({ width: 320, height: 568 });
    await frigateApp.goto("/review");
    // in the middle, where the button for new items comes up
    await page.locator(".review-item").first().click({ trial: true });
  });
});

test.describe("A phone on its side @medium @mobile", () => {
  test.beforeEach(async ({ page }) => {
    test.skip(test.info().project.name !== "mobile", "phones");
    await page.setViewportSize({ width: 844, height: 390 });
  });

  test("a high calendar scrolls instead of being cut off", async ({
    frigateApp,
  }) => {
    const { page } = frigateApp;
    await frigateApp.goto("/explore");
    await page.getByRole("button", { name: /Select a date/ }).click();
    const drawer = page.getByRole("dialog");
    await expect(drawer).toBeVisible();
    await expectInWindow(page, drawer);
  });

  test("a high dialog scrolls down to its buttons", async ({ frigateApp }) => {
    const { page } = frigateApp;
    await frigateApp.goto("/settings?page=cameraManagement");
    await page
      .getByRole("button", { name: "Edit camera details" })
      .first()
      .click();
    const dialog = page.getByRole("dialog");
    await expect(dialog).toBeVisible();
    await expectInWindow(page, dialog);
    const save = dialog.getByRole("button", { name: "Save" });
    await save.scrollIntoViewIfNeeded();
    await expect(save).toBeInViewport();
  });
});

test.describe("An upright tablet @medium", () => {
  test("the fields of the settings are wide enough to read them", async ({
    frigateApp,
  }) => {
    test.skip(frigateApp.isMobile, "phones have no menu next to them");
    const { page } = frigateApp;
    await page.setViewportSize({ width: 768, height: 1024 });
    await page.route("**/api/config/raw_paths", (route) =>
      route.fulfill({ json: {} }),
    );
    await page.route("**/api/config/schema.json", (route) =>
      route.fulfill({ json: CONFIG_SCHEMA }),
    );
    await frigateApp.goto("/settings?page=systemMqtt");
    const field = page.locator("#root_host");
    await expect(field).toBeVisible();
    // the menu takes a third of the window
    expect((await field.boundingBox())!.width).toBeGreaterThan(200);
    await expectInWindow(page, page.getByRole("switch").first());
  });
});
