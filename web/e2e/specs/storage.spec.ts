/**
 * Storage tab tests -- MEDIUM tier.
 *
 * It shows how much room the recordings take on the first disk, or on both disks if
 * there is a second one. What the server can't delete stays, and it says why.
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
