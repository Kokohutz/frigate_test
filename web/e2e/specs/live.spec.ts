/**
 * Live page tests -- CRITICAL tier.
 *
 * Dashboard grid, single-camera controls, feature toggles (with WS
 * frame assertions), context menu, birdseye, and mobile layout.
 * Also absorbs the PTZ preset-dropdown regression tests from the
 * now-deleted ptz-overlay.spec.ts.
 */

import { test, expect } from "../fixtures/frigate-test";
import { LivePage } from "../pages/live.page";
import { PeopleServer, seen } from "../helpers/people";
import { installWsFrameCapture, waitForWsFrame } from "../helpers/ws-frames";
import {
  expectBodyInteractive,
  waitForBodyInteractive,
} from "../helpers/overlay-interaction";

const PTZ_CAMERA = "front_door";
const PRESET_NAMES = ["home", "driveway", "front_porch"];

test.describe("Live Dashboard @critical", () => {
  test("every configured camera renders on the dashboard", async ({
    frigateApp,
  }) => {
    await frigateApp.goto("/");
    const live = new LivePage(frigateApp.page, !frigateApp.isMobile);
    for (const cam of ["front_door", "backyard", "garage"]) {
      await expect(live.cameraCard(cam)).toBeVisible({ timeout: 10_000 });
    }
  });

  test("clicking a camera card opens the single-camera view via hash", async ({
    frigateApp,
  }) => {
    await frigateApp.goto("/");
    const live = new LivePage(frigateApp.page, !frigateApp.isMobile);
    await live.cameraCard("front_door").first().click({ timeout: 10_000 });
    await expect(frigateApp.page).toHaveURL(/#front_door/);
  });

  test("birdseye route renders without crash", async ({ frigateApp }) => {
    await frigateApp.goto("/#birdseye");
    await expect(frigateApp.page.locator("body")).toBeVisible();
    await expect(frigateApp.page.locator("#pageRoot")).toBeVisible();
  });

  test("empty group shows fallback content", async ({ frigateApp }) => {
    await frigateApp.page.goto("/?group=nonexistent");
    await frigateApp.page.waitForSelector("#pageRoot", { timeout: 10_000 });
    await expect(frigateApp.page.locator("#pageRoot")).toBeVisible();
  });
});

test.describe("Live Single Camera — desktop controls @critical", () => {
  test.skip(
    ({ frigateApp }) => frigateApp.isMobile,
    "Desktop-only header controls",
  );

  test("single-camera view shows Back and History buttons", async ({
    frigateApp,
  }) => {
    await frigateApp.goto("/#front_door");
    const live = new LivePage(frigateApp.page, true);
    await expect(live.backButton).toBeVisible({ timeout: 5_000 });
    await expect(live.historyButton).toBeVisible();
  });

  test("feature toggles render (at least 3)", async ({ frigateApp }) => {
    await frigateApp.goto("/#front_door");
    const live = new LivePage(frigateApp.page, true);
    // Wait for the single-camera header to render before counting toggles.
    await expect(live.backButton).toBeVisible({ timeout: 5_000 });
    await expect(live.featureToggles.first()).toBeVisible({ timeout: 5_000 });
    const count = await live.featureToggles.count();
    expect(count).toBeGreaterThanOrEqual(3);
  });

  test("clicking a feature toggle sends the matching WS frame", async ({
    frigateApp,
  }) => {
    await installWsFrameCapture(frigateApp.page);
    await frigateApp.goto("/#front_door");
    const live = new LivePage(frigateApp.page, true);
    // Wait for feature toggles to render (WS camera_activity must arrive first).
    await expect(live.activeFeatureToggles.first()).toBeVisible({
      timeout: 5_000,
    });
    const activeBefore = await live.activeFeatureToggles.count();
    expect(activeBefore).toBeGreaterThan(0);

    await live.activeFeatureToggles.first().click();

    // The toggle dispatches a frame on <camera>/<feature>/set — match on
    // front_door/ prefix + /set suffix (any feature).
    await waitForWsFrame(
      frigateApp.page,
      (frame) => frame.includes("front_door/") && frame.includes("/set"),
      {
        message:
          "feature toggle should dispatch a <camera>/<feature>/set frame",
      },
    );
  });

  test("keyboard shortcut f does not crash", async ({ frigateApp }) => {
    await frigateApp.goto("/");
    await frigateApp.page.keyboard.press("f");
    await expect(frigateApp.page.locator("body")).toBeVisible();
    // Note: headless Chromium rejects fullscreen requests without a user
    // gesture, so document.fullscreenElement cannot be asserted reliably
    // in e2e. We assert the keypress doesn't crash the app; real
    // fullscreen behavior is covered by manual testing.
  });

  test("settings gear opens a dropdown with Stream/Play menu items", async ({
    frigateApp,
  }) => {
    await frigateApp.goto("/#front_door");
    // Wait for the single-camera view to render — use the Back button
    // as a deterministic marker.
    const live = new LivePage(frigateApp.page, true);
    await expect(live.backButton).toBeVisible({ timeout: 10_000 });

    // The gear icon button is the last button-like element in the
    // single-camera header. Clicking it opens a Radix dropdown.
    const gearButtons = frigateApp.page.locator("button:has(svg)");
    const count = await gearButtons.count();
    expect(count).toBeGreaterThan(0);
    await gearButtons.last().click();

    const menu = frigateApp.page
      .locator('[role="menu"], [data-radix-menu-content]')
      .first();
    await expect(menu).toBeVisible({ timeout: 3_000 });
    await frigateApp.page.keyboard.press("Escape");
    await expect(menu).not.toBeVisible({ timeout: 3_000 });
  });
});

test.describe("Live Context Menu (desktop) @critical", () => {
  test.skip(
    ({ frigateApp }) => frigateApp.isMobile,
    "Right-click is desktop-only",
  );

  test("right-click opens the context menu", async ({ frigateApp }) => {
    await frigateApp.goto("/");
    const live = new LivePage(frigateApp.page, true);
    const menu = await live.openContextMenuOn("front_door");
    await expect(menu).toBeVisible({ timeout: 5_000 });
  });

  test("context menu closes on Escape and leaves body interactive", async ({
    frigateApp,
  }) => {
    await frigateApp.goto("/");
    const live = new LivePage(frigateApp.page, true);
    const menu = await live.openContextMenuOn("front_door");
    await expect(menu).toBeVisible({ timeout: 5_000 });
    await frigateApp.page.keyboard.press("Escape");
    await expect(menu).not.toBeVisible();
    await waitForBodyInteractive(frigateApp.page);
    await expectBodyInteractive(frigateApp.page);
  });
});

test.describe("Live PTZ preset dropdown @critical", () => {
  // Migrated from ptz-overlay.spec.ts. Guards:
  //  1. After selecting a preset, the "Presets" tooltip must not re-pop.
  //  2. Keyboard shortcuts after close should not re-open the dropdown.

  test("selecting a preset closes menu cleanly and does not re-open on keyboard", async ({
    frigateApp,
  }) => {
    test.skip(frigateApp.isMobile, "PTZ preset dropdown is desktop-only");

    await frigateApp.api.install({
      config: {
        cameras: {
          [PTZ_CAMERA]: { onvif: { host: "10.0.0.50" } },
        },
      },
    });
    await frigateApp.page.route(`**/api/${PTZ_CAMERA}/ptz/info`, (route) =>
      route.fulfill({
        json: {
          name: PTZ_CAMERA,
          features: ["pt", "zoom"],
          presets: PRESET_NAMES,
          profiles: [],
        },
      }),
    );

    await installWsFrameCapture(frigateApp.page);
    await frigateApp.goto(`/#${PTZ_CAMERA}`);

    const presetTrigger = frigateApp.page.getByRole("button", {
      name: /presets/i,
    });
    await expect(presetTrigger.first()).toBeVisible({ timeout: 5_000 });
    await presetTrigger.first().click();

    const menu = frigateApp.page
      .locator('[role="menu"], [data-radix-menu-content]')
      .first();
    await expect(menu).toBeVisible({ timeout: 3_000 });

    await menu.getByRole("menuitem", { name: PRESET_NAMES[0] }).first().click();
    await expect(menu).not.toBeVisible({ timeout: 3_000 });

    await waitForWsFrame(
      frigateApp.page,
      (frame) =>
        frame.includes(`"${PTZ_CAMERA}/ptz"`) &&
        frame.includes(`preset_${PRESET_NAMES[0]}`),
    );

    await waitForBodyInteractive(frigateApp.page);
    await expectBodyInteractive(frigateApp.page);

    await expect
      .poll(
        async () =>
          frigateApp.page
            .locator('[role="tooltip"]')
            .filter({ hasText: /presets/i })
            .isVisible()
            .catch(() => false),
        { timeout: 1_000 },
      )
      .toBe(false);

    await frigateApp.page.keyboard.press("ArrowUp");
    await frigateApp.page.keyboard.press("Space");
    await frigateApp.page.keyboard.press("Enter");
    await expect
      .poll(() => menu.isVisible().catch(() => false), { timeout: 1_000 })
      .toBe(false);
  });
});

test.describe("Live mobile layout @critical @mobile", () => {
  test("mobile dashboard has no sidebar and renders cameras", async ({
    frigateApp,
  }) => {
    test.skip(!frigateApp.isMobile, "Mobile-only");
    await frigateApp.goto("/");
    await expect(frigateApp.page.locator("aside")).toHaveCount(0);
    const live = new LivePage(frigateApp.page, false);
    await expect(live.cameraCard("front_door")).toBeVisible({
      timeout: 10_000,
    });
  });

  test("mobile camera tap opens single view", async ({ frigateApp }) => {
    test.skip(!frigateApp.isMobile, "Mobile-only");
    await frigateApp.goto("/");
    const live = new LivePage(frigateApp.page, false);
    await live.cameraCard("front_door").first().click({ timeout: 10_000 });
    await expect(frigateApp.page).toHaveURL(/#front_door/);
  });

  test("a camera explains itself in words on an upright phone", async ({
    frigateApp,
  }) => {
    test.skip(!frigateApp.isMobile, "Mobile-only");
    const { page } = frigateApp;
    const now = Date.now() / 1000;
    const review = {
      id: "1.5-seen",
      camera: "front_door",
      start_time: now - 600,
      end_time: now - 580,
      severity: "alert",
      thumb_path: "/media/frigate/clips/review/thumb.webp",
      has_been_reviewed: false,
      data: { detections: [], objects: ["person"], audio: [], zones: [] },
    };
    await page.route(/\/api\/review\?.*limit=8/, (route) =>
      route.fulfill({
        json: route.request().url().includes("cameras=front_door")
          ? [review]
          : [],
      }),
    );
    let recordings = 0;
    await page.route("**/api/events/front_door/on_demand/create", (route) => {
      recordings++;
      return route.fulfill({ json: { success: true, event_id: "7.5-hand" } });
    });
    await frigateApp.goto("/#front_door");

    // whose picture it is, and what can be done, without guessing from icons
    await expect(
      page.getByRole("heading", { name: "front door" }),
    ).toBeVisible();
    const panel = page.getByTestId("phone-camera-panel");
    await expect(panel.getByRole("button", { name: "Photo" })).toBeVisible();
    await expect(panel.getByText("Last seen here")).toBeAttached();

    await panel.getByRole("button", { name: "Record" }).click();
    await expect(panel.getByRole("button", { name: "Stop" })).toBeVisible();
    expect(recordings).toBe(1);

    // nothing sticks out to the side
    expect(
      await panel.evaluate((e) => e.scrollWidth - e.clientWidth),
    ).toBeLessThanOrEqual(0);

    // what happened there leads to the recording
    const seen = panel.getByRole("button", { name: /person/i });
    await expect(seen).toContainText("Alert");
    await seen.click();
    await expect(page).toHaveURL(/\/review/);
  });

  test("who was there can get a name on the page of the camera", async ({
    frigateApp,
  }) => {
    test.skip(!frigateApp.isMobile, "Mobile-only");
    const { page } = frigateApp;
    const now = Date.now() / 1000;
    const server = new PeopleServer(seen(["old/Nina"]));
    await server.install(page);
    const review = (
      id: string,
      detections: string[],
      sub_labels: string[],
    ) => ({
      ...{ id, camera: "front_door", severity: "detection" },
      ...{ start_time: now - 600, end_time: now - 580 },
      ...{ thumb_path: `/clips/${id}.webp`, has_been_reviewed: false },
      data: {
        detections,
        objects: ["person"],
        audio: [],
        zones: [],
        sub_labels,
      },
    });
    await page.route(/\/api\/review\?.*limit=8/, (route) =>
      route.fulfill({
        json: [
          review(
            "one",
            ["1.5-one"],
            server.given.map(({ name }) => name),
          ),
          // nobody could tell which of them is meant
          review("two", ["2.5-two", "3.5-three"], []),
        ],
      }),
    );
    await frigateApp.goto("/#front_door");
    const panel = page.getByTestId("phone-camera-panel");
    await expect(panel.locator("li")).toHaveCount(2);
    const ask = panel.getByRole("button", { name: "Who is this?" });
    await expect(ask).toHaveCount(1);
    expect(
      await panel.evaluate((e) => e.scrollWidth - e.clientWidth),
    ).toBeLessThanOrEqual(0);
    await ask.click();
    await page
      .getByRole("dialog")
      .getByRole("button", { name: /^Nina/ })
      .click();
    await expect(panel.locator("li").first()).toContainText("Nina");
    await expect(ask).toHaveCount(0);
    expect(server.given).toEqual([{ ids: ["1.5-one"], name: "Nina" }]);
  });

  test("turning the phone keeps the picture and leaves the words", async ({
    frigateApp,
  }) => {
    test.skip(!frigateApp.isMobile, "Mobile-only");
    const { page } = frigateApp;
    await frigateApp.goto("/#front_door");
    const panel = page.getByTestId("phone-camera-panel");
    await expect(panel).toBeVisible();
    const size = page.viewportSize()!;
    await page.setViewportSize({ width: size.height, height: size.width });
    await expect(panel).toHaveCount(0);
    await page.setViewportSize(size);
    await expect(panel).toBeVisible();
  });

  test("mobile onvif single-camera view loads without freezing body", async ({
    frigateApp,
  }) => {
    test.skip(!frigateApp.isMobile, "Mobile-only");
    // Migrated from ptz-overlay.spec.ts — dismissable-layer dedupe smoke test.
    await frigateApp.api.install({
      config: {
        cameras: { [PTZ_CAMERA]: { onvif: { host: "10.0.0.50" } } },
      },
    });
    await frigateApp.page.route(`**/api/${PTZ_CAMERA}/ptz/info`, (route) =>
      route.fulfill({
        json: {
          name: PTZ_CAMERA,
          features: ["pt", "zoom"],
          presets: PRESET_NAMES,
          profiles: [],
        },
      }),
    );
    await frigateApp.goto(`/#${PTZ_CAMERA}`);
    await expectBodyInteractive(frigateApp.page);
    await expect(frigateApp.page.locator("body")).toBeVisible();
  });
});

test.describe("Live camera groups @medium", () => {
  test("a group with an invalid icon renders a fallback icon", async ({
    frigateApp,
  }) => {
    await frigateApp.installDefaults({
      config: {
        camera_groups: {
          outdoor: { cameras: ["front_door"], icon: "generic" },
        },
      },
    });
    await frigateApp.goto("/");
    const group = frigateApp.page
      .locator('[aria-label="Camera Groups"]:not([inert] *)')
      .first();
    await expect(group.locator("svg")).toBeVisible({ timeout: 10_000 });
  });
});
