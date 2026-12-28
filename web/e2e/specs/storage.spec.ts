/**
 * Storage tab tests -- MEDIUM tier.
 *
 * It shows how much room the recordings take on the first disk, or on both disks if
 * there is a second one. What the server can't delete stays, and it says why. Admins
 * choose for how many days footage is kept, and how much storage it may take.
 */
import { test, expect, type FrigateApp } from "../fixtures/frigate-test";
import { START, openRecording } from "../helpers/recording";
import {
  CONFIG_SCHEMA,
  DiskServer,
  lostDisk,
  oneDisk,
  twoDisks,
} from "../helpers/second-disk";

const GIB = 1024;

/** What the cameras take up on all disks. */
const CAMERAS = {
  front_door: { usage: 600 * GIB, bandwidth: 700, usage_percent: 63 },
  backyard: { usage: 350 * GIB, bandwidth: 400, usage_percent: 37 },
};

/** Somebody who has walked by. */
const WALK = {
  id: "walk",
  camera: "front_door",
  start_time: START + 2,
  end_time: START + 30,
  severity: "alert",
  has_been_reviewed: true,
  thumb_path: "/media/frigate/clips/review/thumb-front_door-walk.webp",
  data: { objects: ["person"], sub_labels: [], zones: [], audio: [] },
};

async function open(app: FrigateApp, server: DiskServer) {
  const { page } = app;
  const { total, used, free } = server.status.first.space;
  const disk = { total, used, free, mount_type: "ext4" };
  await app.installDefaults({
    configSchema: CONFIG_SCHEMA,
    stats: { service: { storage: { "/media/frigate/recordings": disk } } },
  });
  await server.install(page);
  await page.route("**/api/recordings/storage", (route) =>
    route.fulfill({ json: CAMERAS }),
  );
  await app.goto("/system#storage");
  await expect(page.getByText("/dev/shm")).toBeVisible();
  return page;
}

test.describe("the Storage tab @medium @mobile", () => {
  test("offers a second disk to those who don't have one", async ({
    frigateApp,
  }) => {
    const page = await open(frigateApp, new DiskServer(oneDisk()));
    await expect(page.getByText("Second disk", { exact: true })).toHaveCount(0);
    await page
      .getByRole("link", { name: "Move older recordings to a second disk" })
      .click();
    await expect(page.getByText("Frigate has found this disk:")).toBeVisible();
  });

  test("shows both disks", async ({ frigateApp }) => {
    const run = { is_early: false, size: 90, moved: 1, moved_size: 30 };
    const server = new DiskServer(twoDisks({ run }));
    const page = await open(frigateApp, server);
    const [first, second] = ["First disk", "Second disk"].map((name) =>
      page.getByRole("region", { name, exact: true }),
    );
    await expect(first).toContainText("70 GiB of 250 GiB");
    await expect(second).toContainText("3.03 TiB of 3.91 TiB");
    await expect(page.getByText("30 MiB of 90 MiB have moved.")).toBeVisible();
    // the cameras' recordings are on both
    await expect(page.getByText("950.00 GiB")).toBeVisible();

    await page.getByRole("link", { name: "Second disk settings" }).click();
    await expect(
      page.getByRole("switch", { name: "Move older recordings" }),
    ).toBeVisible();
  });

  test("says if the second one is gone", async ({ frigateApp }) => {
    const server = new DiskServer(lostDisk());
    const page = await open(frigateApp, server);
    await expect(page.getByText("The second disk isn't there")).toBeVisible();
    server.onChange = () => {
      server.status = twoDisks();
    };
    await page.getByRole("button", { name: "Check again" }).click();
    await expect(page.getByText("The second disk isn't there")).toHaveCount(0);
  });
});

/** What the storage page shows about the limits, and what it saves. */
async function openLimits(
  app: FrigateApp,
  {
    record,
    others = null,
    isTooSmall = false,
  }: { record: object; others?: number | null; isTooSmall?: boolean },
) {
  const { page } = app;
  await app.installDefaults({
    config: { record },
    stats: {
      service: {
        other_files_size: others,
        storage_limit_too_small: isTooSmall,
        storage: {
          "/media/frigate/recordings": {
            total: 2000 * GIB,
            used: 1000 * GIB,
            free: 1000 * GIB,
            mount_type: "ext4",
          },
        },
      },
    },
  });
  await new DiskServer(oneDisk(), { record }).install(page);
  await page.route("**/api/recordings/storage", (route) =>
    route.fulfill({ json: CAMERAS }),
  );
  const saved: object[] = [];
  await page.route("**/api/config/set", (route) => {
    saved.push(route.request().postDataJSON());
    return route.fulfill({ json: { success: true } });
  });
  await app.goto("/system#storage");
  const card = page.getByRole("region", { name: "How much footage to keep" });
  await expect(card).toBeVisible();
  return { page, card, saved, dialog: page.getByRole("dialog") };
}

test.describe("how much footage is kept @medium @mobile", () => {
  test("can be limited by days and storage", async ({ frigateApp }) => {
    const { card, saved, dialog } = await openLimits(frigateApp, {
      record: { continuous: { days: 7 }, max_gb: null },
    });
    await expect(card).toContainText("All footage of the last 7 days is kept.");
    await expect(card).toContainText("Frigate may use the whole disk.");
    await card.getByRole("button", { name: "Change days and storage" }).click();

    // 1100 MB an hour, and 1950 GB of room
    await expect(dialog).toContainText(
      "about 25.8 GiB a day, so there's room for about 75 days. That's enough",
    );
    const days = dialog.getByLabel("Keep all footage for");
    await days.fill("90");
    await expect(dialog).toContainText("overwritten earlier");

    // going to the field is enough to choose it
    const limit = dialog.getByRole("spinbutton", { name: "Use at most" });
    await limit.fill("1200");
    await expect(dialog.getByRole("radio", { name: "A limit" })).toBeChecked();
    await expect(dialog).toContainText("room for about 46 days");
    await expect(dialog).not.toContainText("Saving deletes");
    await dialog.getByRole("button", { name: "Save" }).click();
    await expect(dialog).toHaveCount(0);
    expect(saved).toEqual([
      {
        requires_restart: 0,
        update_topic: "config/cameras/*/record",
        config_data: { record: { continuous: { days: 90 }, max_gb: 1200 } },
      },
    ]);
  });

  test("says what a smaller limit deletes", async ({ frigateApp }) => {
    const { page, card, saved, dialog } = await openLimits(frigateApp, {
      record: { continuous: { days: 0 }, max_gb: 1500 },
      others: 50 * GIB,
    });
    await expect(card).toContainText("Only footage of alerts, detections");
    await expect(card).toContainText("Frigate uses at most 1.46 TiB");
    await expect(page.getByText("including 50 GiB of clips")).toBeVisible();
    await card.getByRole("button", { name: "Change days and storage" }).click();
    const limit = dialog.getByRole("spinbutton", { name: "Use at most" });
    await limit.fill("900");
    await expect(dialog).toContainText(
      "Frigate uses 0.977 TiB now. Saving deletes the oldest 100 GiB",
    );
    await expect(
      dialog.getByRole("button", { name: "Save and delete the oldest" }),
    ).toBeEnabled();

    await limit.fill("0");
    await expect(dialog).toContainText("at least 1 GB");
    await expect(dialog.getByRole("button", { name: "Save" })).toBeDisabled();
    await limit.fill("3000");
    await expect(dialog).toContainText("The disk only has 1.95 TiB");

    await dialog.getByRole("radio", { name: "The whole disk" }).click();
    await dialog.getByRole("button", { name: "Save" }).click();
    await expect(dialog).toHaveCount(0);
    expect(saved).toMatchObject([
      { config_data: { record: { continuous: { days: 0 }, max_gb: "" } } },
    ]);
  });

  test("warns if there's no room left for recordings", async ({
    frigateApp,
  }) => {
    const { card } = await openLimits(frigateApp, {
      record: { continuous: { days: 7 }, max_gb: 10 },
      others: 12 * GIB,
      isTooSmall: true,
    });
    await expect(card.getByRole("status")).toContainText("no room left");
  });
});

test.describe("recordings on a disk that's gone @medium @mobile", () => {
  test("can't be deleted, which it says", async ({ frigateApp }) => {
    const { isMobile, page } = frigateApp;
    let asked = 0;
    await openRecording(frigateApp, {
      mock: async () => {
        await page.route(/\/api\/review(\?|$)/, (route) =>
          route.fulfill({ json: [WALK] }),
        );
        await page.route("**/api/reviews/delete", async (route) => {
          asked++;
          const json = { success: false, message: "The disk isn't connected" };
          await route.fulfill({ status: 409, json });
        });
      },
    });

    if (isMobile) {
      await page
        .getByRole("button", { name: "Select timeline or events list" })
        .click();
      await page.getByRole("dialog").getByText("Events").click();
    } else {
      await page.getByRole("radio", { name: "Select events" }).click();
    }

    const card = page.locator(`img[src*="${WALK.id}"]`);
    // a long touch does the same as the right button of a mouse
    await card.dispatchEvent("contextmenu", { bubbles: true });
    await page.getByText("Delete", { exact: true }).click();
    const dialog = page.getByRole("alertdialog", { name: "Confirm Delete" });
    await expect(dialog).toContainText("delete all recorded video");
    await dialog.getByRole("button", { name: "Delete" }).click();
    await expect(
      page.getByText("Failed to delete: The disk isn't connected"),
    ).toBeVisible();
    await expect(card).toBeVisible();
    expect(asked).toBe(1);
  });
});
