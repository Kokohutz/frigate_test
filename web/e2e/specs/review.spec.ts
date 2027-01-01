/**
 * Review/Events page tests -- CRITICAL tier.
 *
 * Severity tabs, filter popovers, calendar, show-reviewed toggle,
 * timeline, and the nested-overlay regression migrated from
 * radix-overlay-regressions.spec.ts.
 */

import { test, expect, type FrigateApp } from "../fixtures/frigate-test";
import { BasePage } from "../pages/base.page";
import { tickOffWatched } from "../helpers/reviewed";
import { ReviewPage } from "../pages/review.page";
import {
  expectBodyInteractive,
  waitForBodyInteractive,
} from "../helpers/overlay-interaction";

test.describe("Review — severity tabs @critical", () => {
  test("tabs render with Alerts default-on", async ({ frigateApp }) => {
    await frigateApp.goto("/review");
    const review = new ReviewPage(frigateApp.page, !frigateApp.isMobile);
    await expect(review.alertsTab).toBeVisible({ timeout: 10_000 });
    await expect(review.detectionsTab).toBeVisible();
    await expect(review.motionTab).toBeVisible();
    await expect(review.alertsTab).toHaveAttribute("data-state", "on");
  });

  test("clicking Detections flips data-state", async ({ frigateApp }) => {
    await frigateApp.goto("/review");
    const review = new ReviewPage(frigateApp.page, !frigateApp.isMobile);
    await expect(review.alertsTab).toBeVisible({ timeout: 10_000 });
    await review.detectionsTab.click();
    await expect(review.detectionsTab).toHaveAttribute("data-state", "on");
    await expect(review.alertsTab).toHaveAttribute("data-state", "off");
  });

  test("clicking Motion flips data-state", async ({ frigateApp }) => {
    await frigateApp.goto("/review");
    const review = new ReviewPage(frigateApp.page, !frigateApp.isMobile);
    await expect(review.alertsTab).toBeVisible({ timeout: 10_000 });
    await review.motionTab.click();
    await expect(review.motionTab).toHaveAttribute("data-state", "on");
  });

  test("switching back to Alerts works", async ({ frigateApp }) => {
    await frigateApp.goto("/review");
    const review = new ReviewPage(frigateApp.page, !frigateApp.isMobile);
    await review.detectionsTab.click();
    await expect(review.detectionsTab).toHaveAttribute("data-state", "on");
    await review.alertsTab.click();
    await expect(review.alertsTab).toHaveAttribute("data-state", "on");
  });

  test("switching tabs updates active data-state (client-side filter)", async ({
    frigateApp,
  }) => {
    // The severity tabs filter the already-fetched review data client-side;
    // they do not trigger a new /api/review network request. This test
    // verifies the state-change assertion that the tab switch takes effect.
    await frigateApp.goto("/review");
    const review = new ReviewPage(frigateApp.page, !frigateApp.isMobile);
    await expect(review.alertsTab).toBeVisible({ timeout: 10_000 });
    await expect(review.alertsTab).toHaveAttribute("data-state", "on");
    await review.detectionsTab.click();
    await expect(review.detectionsTab).toHaveAttribute("data-state", "on");
    await expect(review.alertsTab).toHaveAttribute("data-state", "off");
  });
});

test.describe("Review — filters (desktop) @critical", () => {
  test.skip(
    ({ frigateApp }) => frigateApp.isMobile,
    "Filter bar differs on mobile",
  );

  test("Cameras popover lists configured camera names", async ({
    frigateApp,
  }) => {
    await frigateApp.goto("/review");
    const review = new ReviewPage(frigateApp.page, true);
    await expect(review.camerasFilterTrigger).toBeVisible({ timeout: 5_000 });
    await review.camerasFilterTrigger.click();
    await expect(review.filterOverlay).toBeVisible({ timeout: 3_000 });
    await expect(frigateApp.page.getByText("Front Door")).toBeVisible();
  });

  test("closing the Cameras popover with Escape leaves body interactive", async ({
    frigateApp,
  }) => {
    // Migrated from radix-overlay-regressions.spec.ts.
    await frigateApp.goto("/review");
    const review = new ReviewPage(frigateApp.page, true);
    await review.camerasFilterTrigger.click();
    await expect(review.filterOverlay).toBeVisible({ timeout: 3_000 });
    await frigateApp.page.keyboard.press("Escape");
    await expect(review.filterOverlay).not.toBeVisible({ timeout: 3_000 });
    await waitForBodyInteractive(frigateApp.page);
    await expectBodyInteractive(frigateApp.page);
  });

  test("Labels are shown inside the General Filter dialog", async ({
    frigateApp,
  }) => {
    // Labels are surfaced inside the "Filter" button's GeneralFilterContent
    // dialog, not as a standalone top-level button. We open that dialog and
    // confirm labels from the camera config are listed there.
    await frigateApp.goto("/review");
    const filterBtn = frigateApp.page
      .getByRole("button", { name: /^filter$/i })
      .first();
    await expect(filterBtn).toBeVisible({ timeout: 5_000 });
    await filterBtn.click();

    const overlay = frigateApp.page.locator(
      "[data-radix-popper-content-wrapper], [role='dialog']",
    );
    await expect(overlay.first()).toBeVisible({ timeout: 3_000 });
    // The default mock config for front_door tracks "person"
    await expect(overlay.first().getByText(/person/i)).toBeVisible();
    await frigateApp.page.keyboard.press("Escape");
  });

  test("Sounds have a name as well, and come last", async ({ frigateApp }) => {
    const { page } = frigateApp;
    const now = Date.now() / 1000;
    const data = {
      detections: [],
      sub_labels: [],
      significant_motion_areas: [],
      zones: [],
    };
    await page.route(/\/api\/review(\?|$)/, (route) =>
      route.fulfill({
        json: [
          // nobody listens for the first one any more
          { audio: ["knock", "shatter"], objects: [] },
          { audio: [], objects: ["person"] },
        ].map((found, i) => ({
          id: `review-${i}`,
          camera: "front_door",
          start_time: now - 600 - i * 300,
          end_time: now - 580 - i * 300,
          has_been_reviewed: false,
          severity: "alert",
          thumb_path: `/clips/front_door/review-${i}-thumb.jpg`,
          data: { ...data, ...found },
        })),
      }),
    );
    await frigateApp.goto("/review");
    await page.getByRole("button", { name: /^filter$/i }).click();

    const labels = page
      .locator("[data-radix-popper-content-wrapper]")
      .locator("label");
    await expect(labels).toHaveText([
      ...["Alerts", "Detections", "All Labels"],
      ...["Person", "Breaking Glass", "Knocking", "All Zones"],
    ]);
  });

  test("Zones popover lists configured zones inside the General Filter dialog", async ({
    frigateApp,
  }) => {
    // Override config to guarantee a known zone on front_door.
    await frigateApp.installDefaults({
      config: {
        cameras: {
          front_door: {
            zones: {
              front_yard: { coordinates: "0.1,0.1,0.9,0.1,0.9,0.9,0.1,0.9" },
            },
          },
        },
      },
    });
    await frigateApp.goto("/review");
    const filterBtn = frigateApp.page
      .getByRole("button", { name: /^filter$/i })
      .first();
    await expect(filterBtn).toBeVisible({ timeout: 5_000 });
    await filterBtn.click();

    const overlay = frigateApp.page.locator(
      "[data-radix-popper-content-wrapper], [role='dialog']",
    );
    await expect(overlay.first()).toBeVisible({ timeout: 3_000 });
    await expect(overlay.first().getByText(/front.?yard/i)).toBeVisible();
    await frigateApp.page.keyboard.press("Escape");
  });

  test("Calendar trigger opens a date picker popover", async ({
    frigateApp,
  }) => {
    await frigateApp.goto("/review");
    const review = new ReviewPage(frigateApp.page, true);
    await expect(review.calendarTrigger).toBeVisible({ timeout: 5_000 });
    await review.calendarTrigger.click();

    // react-day-picker v9 renders a role="grid" calendar with day cells
    // as buttons inside gridcells (e.g. "Wednesday, April 1st, 2026").
    // The calendar is placed directly in the DOM (not always inside a
    // Radix popper wrapper), so scope by the grid role instead.
    const calendarGrid = frigateApp.page.locator('[role="grid"]').first();
    await expect(calendarGrid).toBeVisible({ timeout: 3_000 });
    const dayButton = calendarGrid.locator('[role="gridcell"] button').first();
    await expect(dayButton).toBeVisible({ timeout: 3_000 });
    await frigateApp.page.keyboard.press("Escape");
  });

  test("Show Reviewed switch flips its checked state", async ({
    frigateApp,
  }) => {
    // "Show Reviewed" is a Radix Switch (role=switch), not a button.
    // It filters review data client-side; it does not trigger a new
    // /api/review network request. Verify the switch state toggles.
    await tickOffWatched(frigateApp);
    await frigateApp.goto("/review");
    const showReviewedSwitch = frigateApp.page.getByRole("switch", {
      name: /show reviewed/i,
    });
    await expect(showReviewedSwitch).toBeVisible({ timeout: 5_000 });

    // Record initial checked state and click to toggle
    const initialChecked =
      await showReviewedSwitch.getAttribute("aria-checked");
    await showReviewedSwitch.click();
    const flippedChecked = initialChecked === "true" ? "false" : "true";
    await expect(showReviewedSwitch).toHaveAttribute(
      "aria-checked",
      flippedChecked,
    );
  });
});

test.describe("Review — timeline (desktop) @critical", () => {
  test.skip(
    ({ frigateApp }) => frigateApp.isMobile,
    "Timeline not shown on mobile",
  );

  test("timeline renders time markers", async ({ frigateApp }) => {
    await frigateApp.goto("/review");
    await expect
      .poll(
        async () => (await frigateApp.page.textContent("#pageRoot")) ?? "",
        { timeout: 10_000 },
      )
      .toMatch(/[AP]M|\d+:\d+/);
  });
});

test.describe("Review — mobile @critical @mobile", () => {
  test.skip(({ frigateApp }) => !frigateApp.isMobile, "Mobile-only");

  test("severity tabs render on mobile", async ({ frigateApp }) => {
    await frigateApp.goto("/review");
    const review = new ReviewPage(frigateApp.page, false);
    await expect(review.alertsTab).toBeVisible({ timeout: 10_000 });
    await expect(review.detectionsTab).toBeVisible();
  });

  test("back navigation returns to Live", async ({ frigateApp }) => {
    await frigateApp.goto("/");
    const base = new BasePage(frigateApp.page, false);
    await base.navigateTo("/review");
    await expect(frigateApp.page).toHaveURL(/\/review/);
    await base.navigateTo("/");
    await expect(frigateApp.page).toHaveURL(/\/$/);
  });
});

test.describe("Review select all @high @mobile", () => {
  // Three unreviewed alerts so that selecting one item leaves more to select.
  const now = Date.now() / 1000;
  const selectAllReviews = Array.from({ length: 3 }, (_, i) => ({
    id: `select-all-review-${i}`,
    camera: "front_door",
    start_time: now - 600 - i * 300,
    end_time: now - 580 - i * 300,
    has_been_reviewed: false,
    severity: "alert",
    thumb_path: `/clips/front_door/select-all-review-${i}-thumb.jpg`,
    data: {
      audio: [],
      detections: [`person-${i}`],
      objects: ["person"],
      sub_labels: [],
      significant_motion_areas: [],
      zones: ["front_yard"],
    },
  }));

  test.beforeEach(async ({ frigateApp }) => {
    await frigateApp.page.route(/\/api\/review(\?|$)/, (route) =>
      route.fulfill({ json: selectAllReviews }),
    );
    await frigateApp.page.route(/\/api\/review\/summary/, (route) =>
      route.fulfill({
        json: {
          last24Hours: {
            reviewed_alert: 0,
            reviewed_detection: 0,
            total_alert: selectAllReviews.length,
            total_detection: 0,
          },
        },
      }),
    );
  });

  test("mobile action group selects every review item", async ({
    frigateApp,
  }) => {
    test.skip(!frigateApp.isMobile, "Mobile-only");

    await frigateApp.goto("/review");
    const review = new ReviewPage(frigateApp.page, false);
    const thumbnail = review.reviewItems.first().locator("img").first();
    await expect(thumbnail).toBeVisible({ timeout: 10_000 });

    // The mobile project uses an iOS user agent, where a long press
    // (touchstart held past the use-contextmenu delay) starts selection.
    await thumbnail.dispatchEvent("touchstart");
    await expect(frigateApp.page.getByText(/1.*selected/i)).toBeVisible({
      timeout: 5_000,
    });

    const selectAll = frigateApp.page.getByText("All", { exact: true });
    await expect(selectAll).toBeVisible();
    await selectAll.click();

    await expect(frigateApp.page.getByText(/3.*selected/i)).toBeVisible();
    // Nothing is left to select, so the control goes away.
    await expect(selectAll).toHaveCount(0);
  });

  test("desktop action group has no select all control", async ({
    frigateApp,
  }) => {
    test.skip(frigateApp.isMobile, "Desktop-only");

    await frigateApp.goto("/review");
    const review = new ReviewPage(frigateApp.page, true);
    await expect(review.reviewItems.first()).toBeVisible({ timeout: 10_000 });

    // PreviewThumbnailPlayer reads e.metaKey to start multi-select.
    await review.reviewItems.first().click({ modifiers: ["Meta"] });
    await expect(frigateApp.page.getByText(/1.*selected/i)).toBeVisible({
      timeout: 5_000,
    });

    await expect(frigateApp.page.getByText("All", { exact: true })).toHaveCount(
      0,
    );
  });
});

test.describe("Review — what has been watched @high @mobile", () => {
  const now = Date.now() / 1000;
  const segment = (id: string, minutes: number, seen: boolean) => ({
    id,
    camera: "front_door",
    start_time: now - minutes * 60,
    end_time: now - minutes * 60 + 20,
    has_been_reviewed: seen,
    severity: "alert",
    thumb_path: `/clips/front_door/${id}-thumb.jpg`,
    data: {
      audio: [],
      detections: ["person-1"],
      objects: ["person"],
      sub_labels: [],
      significant_motion_areas: [],
      zones: [],
    },
  });

  /** One alert that has been watched, and one that hasn't. */
  async function serve(app: FrigateApp) {
    const reviews = [segment("new", 10, false), segment("seen", 20, true)];
    const marked: string[][] = [];
    await app.page.route(/\/api\/review(\?|$)/, (route) => {
      const unseen = new URL(route.request().url()).searchParams.get(
        "reviewed",
      );
      return route.fulfill({
        json: reviews.filter((r) => unseen != "0" || !r.has_been_reviewed),
      });
    });
    await app.page.route(/\/api\/review\/summary/, (route) =>
      route.fulfill({
        json: {
          last24Hours: {
            reviewed_alert: reviews.filter((r) => r.has_been_reviewed).length,
            reviewed_detection: 0,
            total_alert: 2,
            total_detection: 0,
          },
        },
      }),
    );
    await app.page.route("**/api/reviews/viewed", (route) => {
      const { ids } = route.request().postDataJSON();
      marked.push(ids);
      reviews
        .filter(({ id }) => ids.includes(id))
        .forEach((review) => (review.has_been_reviewed = true));
      return route.fulfill({ json: { success: true } });
    });
    return marked;
  }

  test("stays in the list to be watched again, with nothing to mark", async ({
    frigateApp,
  }) => {
    const { page, isMobile } = frigateApp;
    const marked = await serve(frigateApp);
    await frigateApp.goto("/review");
    const review = new ReviewPage(page, !isMobile);
    await expect(review.reviewItems).toHaveCount(2);
    await expect(review.alertsTab).toContainText("2");
    await expect(page.getByText(/reviewed/i)).toHaveCount(0);
    await expect(page.getByRole("button", { name: /reviewed/i })).toHaveCount(
      0,
    );

    // watched, and still there
    await review.reviewItems.first().click();
    await expect(review.reviewItems).toHaveCount(0);
    await page.goBack();
    await expect(review.reviewItems).toHaveCount(2);
    expect(marked).toEqual([]);

    // the same on the dashboard
    await frigateApp.goto("/");
    await expect(page.locator('[data-testid="recent-alert"]')).toHaveCount(2);
    await expect(
      page.getByRole("button", { name: "Mark as Reviewed" }),
    ).toHaveCount(0);
  });

  test("can be ticked off by those who want that", async ({ frigateApp }) => {
    const { page, isMobile } = frigateApp;
    const marked = await serve(frigateApp);
    await tickOffWatched(frigateApp);

    await frigateApp.goto("/");
    await expect(page.locator('[data-testid="recent-alert"]')).toHaveCount(1);

    await frigateApp.goto("/review");
    const review = new ReviewPage(page, !isMobile);
    await expect(review.reviewItems).toHaveCount(1);
    await expect(review.alertsTab).toContainText("1");
    await page
      .getByRole("button", { name: "Mark these items as reviewed" })
      .click();
    await expect(review.reviewItems).toHaveCount(0);
    expect(marked).toEqual([["new"]]);
  });
});

test.describe("Review — times in the timeline @high @mobile", () => {
  test("don't cover each other", async ({ frigateApp }) => {
    const { page, isMobile } = frigateApp;
    // more than fits on the screen, all in the minute after a time that's written there
    const written = Math.floor(Date.now() / 900_000) * 900 - 900;
    await page.route(/\/api\/review(\?|$)/, (route) =>
      route.fulfill({
        json: Array.from({ length: 40 }, (_, i) => ({
          id: `alert-${i}`,
          camera: "front_door",
          start_time: written + 100 - i,
          end_time: written + 110,
          has_been_reviewed: false,
          severity: "alert",
          thumb_path: `/clips/front_door/alert-${i}-thumb.jpg`,
          data: {
            audio: [],
            detections: [`person-${i}`],
            objects: ["person"],
            sub_labels: [],
            significant_motion_areas: [],
            zones: [],
          },
        })),
      }),
    );
    await frigateApp.goto("/review");
    const review = new ReviewPage(page, !isMobile);
    await expect(review.reviewItems.first()).toBeVisible();

    const minute = `:${String(((written / 60) % 60) + 1).padStart(2, "0")}`;
    const covering = () =>
      page.evaluate(
        ([written, minute]) => {
          const times = [
            ...document.querySelectorAll<HTMLElement>("[data-segment-id] *"),
          ]
            .filter(
              (one) => !one.childElementCount && /\d:\d\d/.test(one.innerText),
            )
            .map((one) => ({
              text: one.innerText,
              box: one.getBoundingClientRect(),
            }));
          const start = document.querySelector(
            `[data-segment-id="${written + 60}"]`,
          );
          return {
            // the bold one that says how far down the screen goes
            marked: !!start?.textContent?.includes(minute),
            pairs: times.flatMap((a, i) =>
              times
                .slice(i + 1)
                .filter(
                  (b) =>
                    a.box.top < b.box.bottom - 1 &&
                    b.box.top < a.box.bottom - 1,
                )
                .map((b) => `${a.text} and ${b.text}`),
            ),
          };
        },
        [written, minute] as const,
      );
    await expect.poll(async () => (await covering()).marked).toBe(true);
    expect((await covering()).pairs).toEqual([]);
  });
});
