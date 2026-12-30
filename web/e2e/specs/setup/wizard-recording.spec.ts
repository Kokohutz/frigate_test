/**
 * Setup wizard recording step tests -- MEDIUM tier.
 *
 * Covers how long the disk lasts if the new cameras record all the time.
 */

import type { Page } from "@playwright/test";
import { test, expect } from "../../fixtures/frigate-test";
import { gotoCameraStep, installFirstRun } from "../../helpers/setup-wizard";
import {
  goToStreams,
  HOST,
  mockStreamSearch,
  SUB,
} from "../../helpers/stream-search";

const GIB = 1024;

/** Add a camera with a single stream. */
async function addCamera(page: Page, name: string) {
  await page.getByRole("button", { name: /^Add (Another )?Camera$/ }).click();
  const dialog = page.getByRole("dialog");
  await dialog.getByPlaceholder(/front_door/i).fill(name);
  await dialog.getByPlaceholder(HOST).fill(HOST);
  await dialog.getByRole("button", { name: "Continue" }).click();
  await goToStreams(dialog);
  await dialog.getByRole("button", { name: "Next" }).click();
  await dialog.getByRole("button", { name: "Save New Camera" }).click();
  await expect(dialog).toHaveCount(0);
}

test.describe("setup wizard recording @medium @mobile", () => {
  test("says how long the disk lasts", async ({ frigateApp, page }) => {
    await installFirstRun(frigateApp, page, {
      stats: {
        service: {
          storage: {
            "/media/frigate/recordings": {
              total: 500 * GIB,
              used: 80 * GIB,
              free: 420 * GIB,
              mount_type: "ext4",
            },
          },
        },
      },
    });
    await mockStreamSearch(page, { streams: [SUB] });
    await frigateApp.gotoAndWait("/", "text=Welcome to Frigate");
    await gotoCameraStep(page);
    await addCamera(page, "front_door");
    await addCamera(page, "backyard");
    await page.getByRole("button", { name: "Next" }).click();
    await expect(page.getByText("Object Detection")).toBeVisible();
    await page.getByRole("button", { name: "Skip" }).click();
    await expect(page.getByText("Hardware Acceleration")).toBeVisible();
    await page.getByRole("button", { name: "Skip" }).click();

    const estimate = page.getByText("fills the disk in roughly");
    await page.getByRole("radio", { name: "Only when" }).click();
    await expect(estimate).toHaveCount(0);
    await page.getByRole("radio", { name: "All the time" }).click();
    // each of them makes about 21 GB a day
    await expect(estimate).toHaveText(
      "With 420 GB free, 2 camera(s) recording around the clock fills the disk in roughly 10 days.",
    );

    await page.getByLabel("Use at most (GB)").fill("210");
    await expect(estimate).toContainText("With 210 GB free");
    await expect(estimate).toContainText("in roughly 5 days");
    const saved = page.waitForRequest("**/api/config/set");
    await page.getByRole("button", { name: "Next" }).click();
    expect((await saved).postDataJSON().config_data).toEqual({
      record: {
        enabled: true,
        alerts: { retain: { days: 7 } },
        detections: { retain: { days: 7 } },
        continuous: { days: 7 },
        max_gb: 210,
      },
    });
  });
});
