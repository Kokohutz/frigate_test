/**
 * Windows that are small in one direction: a phone on its side, and a narrow window on a
 * computer. Nothing may be cut off there, stick out or lie on top of something else.
 */
import { readFileSync } from "node:fs";
import { dirname, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import type { Locator, Page } from "@playwright/test";
import { test, expect } from "../fixtures/frigate-test";
import { openLivePicture } from "../helpers/live-picture";
import { openRecording } from "../helpers/recording";
import { zoomInOn } from "../helpers/zoom";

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

/** Which of the buttons are outside the window, or have something on top. */
function lostButtons(page: Page, names: string[]) {
  return page.evaluate((names) => {
    const buttons = names.map((name) => ({
      name,
      element: document.querySelector(`button[aria-label^="${name}" i]`),
    }));

    return buttons
      .filter(({ element }) => {
        if (!element) {
          return true;
        }

        const { left, top, width, height } = element.getBoundingClientRect();
        const isCovered = [0.1, 0.5, 0.9].some((share) => {
          const y = top + height * share;
          const front = document.elementFromPoint(left + width / 2, y);
          return !element.contains(front);
        });

        return left < 0 || left + width > innerWidth || isCovered;
      })
      .map(({ name }) => name);
  }, names);
}

test.describe("A window with a small picture @medium @mobile", () => {
  test("the buttons of the player are all on the picture", async ({
    frigateApp,
  }) => {
    const { page, isMobile } = frigateApp;
    await page.setViewportSize(
      isMobile ? { width: 320, height: 568 } : { width: 520, height: 700 },
    );
    const walk = await openRecording(frigateApp);
    await walk.showControls();
    const picture = (await page.locator("video").boundingBox())!;
    const buttons = walk.controls.locator("> *");
    const count = await buttons.count();
    expect(count).toBeGreaterThan(8);

    for (let i = 0; i < count; i++) {
      const button = (await buttons.nth(i).boundingBox())!;
      expect(button.x).toBeGreaterThanOrEqual(picture.x);
      expect(button.x + button.width).toBeLessThanOrEqual(
        picture.x + picture.width,
      );
      // in a single row
      const middle = (await walk.controls.boundingBox())!;
      expect(button.y + button.height / 2).toBeCloseTo(
        middle.y + middle.height / 2,
        0,
      );
    }
  });

  test("texts fit in the place of a preview that isn't there", async ({
    frigateApp,
  }) => {
    const { page, isMobile } = frigateApp;
    test.skip(isMobile, "phones don't show the other cameras");
    await page.setViewportSize({ width: 520, height: 700 });
    await openRecording(frigateApp);
    // without the name if the next hour has begun since these tests started
    const texts = page
      .getByText(/^No Preview Found( for (Backyard|Garage))?$/)
      // then there's one behind the recording as well
      .filter({ visible: true });
    await expect(texts).toHaveCount(2);

    for (const text of await texts.all()) {
      const box = (await text.boundingBox())!;
      const place = (await text.locator("..").boundingBox())!;
      expect(box.y).toBeGreaterThanOrEqual(place.y);
      expect(box.y + box.height).toBeLessThanOrEqual(place.y + place.height);
    }
  });
});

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
          "Download instant snapshot",
          "Front Door Settings",
        ]),
      )
      .toEqual([]);

    // its settings are longer than the window, and scroll
    await page.getByRole("button", { name: /Front Door Settings/i }).click();
    await expectInWindow(page, page.getByRole("menu"));
  });

  test("there's room for a long name of the switch below the small map", async ({
    frigateApp,
  }) => {
    const { page } = frigateApp;
    const name = "Draw the edges sharper";
    await openLivePicture(frigateApp, {
      mock: async (page) => {
        // it's always there while it's off
        await page.addInitScript(() =>
          localStorage.setItem("sharp-zoom", "off"),
        );
        await page.route("**/locales/en/views/live.json*", async (route) => {
          const texts = await (await route.fetch()).json();
          texts.zoom.sharper = name;
          await route.fulfill({ json: texts });
        });
      },
    });
    await zoomInOn(frigateApp, page.locator("#player-container"), [0.5, 0.5]);
    const button = page.getByRole("button", { name });
    await expect(button).toHaveAttribute("aria-pressed", "false");
    expect(
      await button
        .getByText(name)
        .evaluate(({ scrollWidth, clientWidth }) => scrollWidth - clientWidth),
    ).toBe(0);

    // it's easier to hit than it looks
    await button.click({ position: { x: 20, y: -5 } });
    await expect(button).toBeHidden();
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

  test("all buttons of a camera can be seen, and the small map makes room", async ({
    frigateApp,
  }) => {
    const { page } = frigateApp;
    // one of the smallest there are
    await page.setViewportSize({ width: 568, height: 320 });
    const live = await openLivePicture(frigateApp);
    await expect
      .poll(() =>
        lostButtons(page, [
          "Go back",
          "Show historical footage",
          "Show where people",
          "Front Door Settings",
        ]),
      )
      .toEqual([]);

    await live.show({ box: [0.4, 0.3, 0.6, 0.9] });
    await expect(live.boxes).toHaveCount(1);
    await zoomInOn(frigateApp, page.locator("#player-container"), [0.5, 0.5]);
    const map = page.getByTestId("zoom-map");
    await expectInWindow(page, map);

    await live.boxes.click();
    const card = page.getByTestId("live-object-card");
    await expectInWindow(page, card);
    await expect(map).toBeHidden();

    // the card is smaller then
    await card.getByRole("button", { name: "Follow" }).click();
    await expectInWindow(page, map);
    await expectInWindow(page, card);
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
