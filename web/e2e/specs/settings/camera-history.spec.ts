/** Moving the history of an old camera to the one that has replaced it. */
import type { Locator, Page } from "@playwright/test";
import { test, expect, type FrigateApp } from "../../fixtures/frigate-test";

const PLAN = {
  recordings: 20000,
  size: 51200,
  start: 1764590400,
  end: 1766923200,
  objects: 1,
  reviews: 40,
  exports: 0,
  staying: 0,
  unreachable: 0,
  shorter: {},
  is_recording: false,
};

const JOB = {
  id: "a",
  job_type: "camera_history",
  status: "running",
  source_camera: "old_yard",
  target_camera: "backyard",
  progress: 0.42,
  skipped: 0,
  error_message: null,
};

type Change = Partial<typeof JOB> | { error_message: string };

/** A server where one history can move. */
async function open(app: FrigateApp, plan: object = {}) {
  const { page } = app;
  const asked: { path: string; body: unknown }[] = [];
  let job: object | null = null;
  await app.installDefaults();
  await page.route("**/api/camera_history", (route) =>
    route.fulfill({
      json: {
        cameras: [
          { name: "front_door", in_config: true },
          { name: "old_yard", in_config: false },
        ],
        job,
      },
    }),
  );
  await page.route("**/api/camera_history/plan?*", (route) =>
    route.fulfill({ json: { ...PLAN, ...plan } }),
  );
  await page.route(/api\/camera_history\/(move|cancel)$/, (route) => {
    const path = new URL(route.request().url()).pathname.split("/").pop()!;
    const body = route.request().postDataJSON();
    asked.push({ path, body });
    job =
      path === "cancel"
        ? { ...JOB, ...job, status: "cancelled" }
        : {
            ...JOB,
            source_camera: body.source,
            target_camera: body.target,
          };
    return route.fulfill({ json: job });
  });
  await app.goto("/settings?page=cameraManagement");
  return {
    asked,
    change: (changes: Change) => {
      job = { ...JOB, ...job, ...changes };
    },
  };
}

const expectNoOverflow = async (dialog: Locator) =>
  expect(
    await dialog.evaluate(
      (element) => element.scrollWidth - element.clientWidth,
    ),
  ).toBeLessThanOrEqual(0);

const dialogOf = (page: Page) =>
  page.getByRole("dialog", { name: "Move a camera's history" });

async function choose(page: Page, source: string, target: string) {
  await page.getByRole("button", { name: "Move history" }).click();
  const dialog = dialogOf(page);
  await dialog.getByLabel("Old camera").click();
  await page.getByRole("option", { name: source }).click();
  await dialog.getByLabel("New camera").click();
  await page.getByRole("option", { name: target }).click();
  return dialog;
}

test.describe("The history of a camera @high @mobile", () => {
  test("moves to a new one", async ({ frigateApp }) => {
    const { page } = frigateApp;
    const { asked, change } = await open(frigateApp);
    const dialog = await choose(page, "old yard (removed)", "Backyard");
    await expect(
      dialog.getByText(
        "50 GiB of recordings, from Dec 1, 2025 to Dec 28, 2025",
      ),
    ).toBeVisible();
    await expect(
      dialog.getByText("1 tracked object", { exact: true }),
    ).toBeVisible();
    await expect(dialog.getByText("40 review items")).toBeVisible();
    await expect(dialog.getByText(/export/)).toHaveCount(1);
    await expectNoOverflow(dialog);

    await dialog.getByRole("button", { name: "Move history" }).click();
    await expect(dialog.getByRole("progressbar")).toBeVisible();
    await expect(dialog.getByText("42%")).toBeVisible();
    expect(asked).toEqual([
      { path: "move", body: { source: "old_yard", target: "backyard" } },
    ]);

    // it goes on without the dialog
    await dialog.getByRole("button", { name: "Close" }).first().click();
    await expect(dialog).toHaveCount(0);
    const button = page.getByRole("button", { name: "Moving history: 42%" });
    await button.click();
    change({ status: "success", progress: 1, skipped: 2 });
    await expect(
      dialog.getByText("Backyard has the history of old yard (removed) now."),
    ).toBeVisible();
    await expect(
      dialog.getByText(/^2 files stayed with old yard/),
    ).toBeVisible();
    // there's nothing left to delete
    await expect(
      dialog.getByRole("button", { name: "Delete a camera" }),
    ).toHaveCount(0);
    await dialog.getByRole("button", { name: "Done" }).click();
    await expect(
      page.getByRole("button", { name: "Move history" }),
    ).toBeVisible();

    // the last one is of no interest any more
    await page.getByRole("button", { name: "Move history" }).click();
    await expect(dialog.getByLabel("Old camera")).toBeVisible();
  });

  test("says what to know before", async ({ frigateApp }) => {
    const { page } = frigateApp;
    await open(frigateApp, {
      start: PLAN.end - 60,
      is_recording: true,
      staying: 7200,
      unreachable: 3,
      shorter: { continuous: [3, 30], alerts: [7, 14] },
    });
    const dialog = await choose(page, "Front Door", "Backyard");

    for (const text of [
      "50 GiB of recordings from Dec 28, 2025",
      /^Backyard keeps footage for fewer days than Front Door/,
      "All recordings: 3 instead of 30 days",
      "Recordings of alerts: 7 instead of 14 days",
      /^Front Door is still recording/,
      /^Video of about 2 hours stays with Front Door/,
      /^3 recordings are on a disk that isn't connected/,
    ]) {
      await expect(dialog.getByText(text)).toBeVisible();
    }

    await expectNoOverflow(dialog);
    const button = dialog.getByRole("button", { name: "Move history" });
    await button.scrollIntoViewIfNeeded();
    await expect(button).toBeInViewport();
  });

  test("can't move to the same camera, nor if there's none", async ({
    frigateApp,
  }) => {
    const { page } = frigateApp;
    await open(frigateApp, { recordings: 0, objects: 0, reviews: 0 });
    const dialog = await choose(page, "Front Door", "Backyard");
    await expect(
      dialog.getByText(
        "There's nothing of Front Door that could move to Backyard.",
      ),
    ).toBeVisible();
    await expect(
      dialog.getByRole("button", { name: "Move history" }),
    ).toBeDisabled();
    await dialog.getByLabel("New camera").click();
    await expect(page.getByRole("option", { name: "Front Door" })).toHaveCount(
      0,
    );
  });

  test("can stop, and go on after a failure", async ({ frigateApp }) => {
    const { page } = frigateApp;
    const { asked, change } = await open(frigateApp);
    const dialog = await choose(page, "Front Door", "Backyard");
    await dialog.getByRole("button", { name: "Move history" }).click();
    await dialog.getByRole("button", { name: "Stop" }).click();
    await expect(dialog.getByText(/^Stopped\. What has moved/)).toBeVisible();
    await dialog.getByRole("button", { name: "Move the rest" }).click();
    await expect(dialog.getByRole("progressbar")).toBeVisible();
    change({ status: "failed", error_message: "No space left on device" });
    await expect(
      dialog.getByText(/The problem was: No space left on device$/),
    ).toBeVisible();
    await dialog.getByRole("button", { name: "Try again" }).click();
    await expect(dialog.getByRole("progressbar")).toBeVisible();
    change({ status: "success", progress: 1 });
    await dialog.getByRole("button", { name: "Delete a camera" }).click();
    await expect(
      page.getByRole("dialog", { name: "Delete Camera" }),
    ).toBeVisible();
    expect(asked.map(({ path }) => path)).toEqual([
      "move",
      "cancel",
      "move",
      "move",
    ]);
  });

  test("shows why it didn't start", async ({ frigateApp }) => {
    const { page } = frigateApp;
    await open(frigateApp);
    await page.route("**/api/camera_history/move", (route) =>
      route.fulfill({
        status: 409,
        json: { detail: "Wait until the media sync is done" },
      }),
    );
    const dialog = await choose(page, "Front Door", "Backyard");
    await dialog.getByRole("button", { name: "Move history" }).click();
    await expect(dialog.getByRole("alert")).toHaveText(
      "Wait until the media sync is done",
    );
  });
});
