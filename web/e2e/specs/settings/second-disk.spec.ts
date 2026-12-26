/**
 * The second disk, where older recordings move by themselves -- HIGH tier.
 *
 * The settings show what's on both disks and what moves, help to add a disk, and say
 * what to do if it's gone. The Storage tab of the System page shows both disks as well.
 */
import { test, expect, type FrigateApp } from "../../fixtures/frigate-test";
import {
  grantClipboardPermissions,
  readClipboard,
} from "../../helpers/clipboard";
import {
  CONFIG_SCHEMA,
  DiskServer,
  emptyDisk,
  FOLDER,
  lostDisk,
  oneDisk,
  TODAY,
  twoDisks,
} from "../../helpers/second-disk";

const GIB = 1024;

const PAGE = "/settings?page=globalSecondDisk";

async function open(app: FrigateApp, server: DiskServer, path = PAGE) {
  const { page } = app;
  await page.clock.setFixedTime(TODAY * 1000);
  await app.installDefaults({ configSchema: CONFIG_SCHEMA });
  await server.install(page);
  await app.goto(path);
  await expect(page.getByText("First disk", { exact: true })).toBeVisible();

  return {
    page,
    folder: page.getByRole("textbox", { name: "Folder of the second disk" }),
    days: page.getByLabel("Days on the first disk"),
    isOn: page.getByRole("switch", { name: "Move older recordings" }),
    save: page.getByRole("button", { name: "Save", exact: true }),
  };
}

const inUtc = (config = {}) => ({
  ui: { timezone: "UTC", time_format: "24hour" as const },
  ...config,
});

test.describe("a second disk @high @mobile", () => {
  test("is used with two clicks, and starts to fill", async ({
    frigateApp,
  }) => {
    const server = new DiskServer(oneDisk(), inUtc());
    const { page, folder, isOn, save } = await open(frigateApp, server);
    await expect(page.getByText("Frigate has found this disk:")).toBeVisible();
    await expect(page.getByText("3.03 TiB of 3.91 TiB free")).toBeVisible();
    await expect(isOn).not.toBeChecked();

    await page.getByRole("button", { name: "Use it" }).click();
    await expect(isOn).toBeChecked();
    await expect(folder).toHaveValue(FOLDER);
    await expect(page.getByText("Save, and older recordings")).toBeVisible();

    const run = { is_early: false, size: 40 * GIB, moved: 1, moved_size: GIB };
    server.onChange = () => {
      server.status = twoDisks({ run });
    };
    await save.click();
    await expect(page.getByText("1 GiB of 40 GiB have moved.")).toBeVisible();
    await expect(page.getByRole("progressbar")).toBeVisible();
    expect(server.saved).toEqual([{ enabled: true, path: FOLDER }]);

    // it goes on without anybody asking for it
    server.status = twoDisks({ run: { ...run, moved_size: 30 * GIB } });
    await expect(page.getByText("30 GiB of 40 GiB have moved.")).toBeVisible();
    server.status = twoDisks({
      last: { time: TODAY, moved: 9000, moved_size: 40 * GIB },
    });
    await expect(page.getByText("Everything that's old enough")).toBeVisible();
    await expect(page.getByText("Last time: Today, 12:00")).toBeVisible();
    await expect(page.getByRole("progressbar")).toHaveCount(0);
  });

  test("shows from when its recordings are", async ({ frigateApp }) => {
    const server = new DiskServer(twoDisks(), inUtc());
    const { page } = await open(frigateApp, server);
    await expect(page.getByText("Jul 13 – Today")).toBeVisible();
    await expect(page.getByText("Jun 13 – Jul 13")).toBeVisible();
    await expect(page.getByText("70 GiB of 250 GiB")).toBeVisible();
    await expect(page.getByText("after 7 days")).toBeVisible();
  });

  test("has to be connected first", async ({ frigateApp }) => {
    const server = new DiskServer(oneDisk(), inUtc());
    server.found = [];
    const { page } = await open(frigateApp, server);
    await expect(page.getByText("Connect the disk to your")).toBeVisible();
    await expect(page.getByRole("button", { name: "Use it" })).toHaveCount(0);

    await grantClipboardPermissions(page.context());
    await page.getByRole("button", { name: /^Copy/ }).first().click();
    await expect
      .poll(() => readClipboard(page))
      .toBe("- /mnt/disk2:/media/second_disk");
  });

  test("has a folder that's checked while it's typed", async ({
    frigateApp,
  }) => {
    const server = new DiskServer(oneDisk(), inUtc());
    server.checks["/media/frigate/more"] = { problem: "own_folder" };
    const { page, folder } = await open(frigateApp, server);
    await folder.fill("/media/frigate/more");
    await expect(
      page.getByText(
        "Frigate keeps other files there. Choose a folder on another disk.",
      ),
    ).toBeVisible();

    // another one is a click away
    await page.getByRole("button", { name: FOLDER, exact: true }).click();
    await expect(folder).toHaveValue(FOLDER);
    await expect(
      page.getByText("This works. 3.03 TiB of 3.91 TiB are free."),
    ).toBeVisible();
    expect(server.asked).toEqual([
      "check /media/frigate/more",
      `check ${FOLDER}`,
    ]);
  });

  test("can rest until the night, and leave room for others", async ({
    frigateApp,
  }) => {
    const server = new DiskServer(twoDisks(), inUtc());
    const { page, days, save } = await open(frigateApp, server);
    await page.getByRole("switch", { name: "Only once a day" }).click();
    await days.fill("3");
    await page.getByRole("button", { name: "Advanced Settings" }).click();
    await page.getByLabel("Limit for the second disk (GB)").fill("2000");

    server.onChange = () => {
      server.status = twoDisks({
        due: { count: 900, size: 2 * GIB },
        next: TODAY + 15 * 3600,
      });
    };
    await save.click();
    await expect(
      page.getByText("2 GiB are old enough. They move at 03:00."),
    ).toBeVisible();
    expect(server.saved).toEqual([{ after_days: 3, hour: 3, max_gb: 2000 }]);

    await page.getByRole("button", { name: "Move now" }).click();
    await expect.poll(() => server.asked).toEqual(["move"]);
  });

  test("makes no sense if recordings are deleted before", async ({
    frigateApp,
  }) => {
    const cameras = { front_door: { record: { enabled_in_config: true } } };
    const server = new DiskServer(twoDisks(), inUtc({ cameras }));
    const { page, days } = await open(frigateApp, server);
    const hint = page.getByText("No camera keeps recordings for that long");
    await expect(days).toHaveValue("7");
    await expect(hint).toHaveCount(0);
    // alerts are kept for ten days
    await days.fill("10");
    await expect(hint).toBeVisible();
    await days.fill("9");
    await expect(hint).toHaveCount(0);
  });

  test("can be full, or both can", async ({ frigateApp }) => {
    const server = new DiskServer(twoDisks({ is_full: true }), inUtc());
    const { page } = await open(frigateApp, server);
    await expect(page.getByText("The second disk can't take")).toBeVisible();

    const run = { is_early: true, size: GIB, moved: 1, moved_size: 0.5 * GIB };
    server.status = twoDisks({ is_full: true, are_both_full: true, run });
    await frigateApp.goto(PAGE);
    await expect(page.getByText("so some move earlier")).toBeVisible();
    await expect(page.getByText("Both disks are full")).toBeVisible();
  });

  test("still plays what's on it when nothing moves any more", async ({
    frigateApp,
  }) => {
    const server = new DiskServer(twoDisks({ enabled: false }), inUtc());
    const { page, isOn } = await open(frigateApp, server);
    await expect(isOn).not.toBeChecked();
    await expect(page.getByText("can still be played")).toBeVisible();
    await expect(page.getByText("after 7 days")).toHaveCount(0);
  });
});

test.describe("if the second disk is gone @high @mobile", () => {
  test("it can come back", async ({ frigateApp }) => {
    const server = new DiskServer(lostDisk(), inUtc());
    const { page } = await open(frigateApp, server);
    await expect(page.getByText("The second disk isn't there")).toBeVisible();
    await expect(
      page.getByText("until it's back: Jun 13 – Jul 13 (800 GiB)."),
    ).toBeVisible();
    await expect(
      page.getByRole("link", { name: "Read the documentation" }).nth(1),
    ).toHaveAttribute("href", /\/guides\/second-disk#problems$/);

    server.refusal = "Frigate is still starting";
    await page.getByRole("button", { name: "Check again" }).click();
    await expect(page.getByText("Frigate is still starting")).toBeVisible();

    server.refusal = null;
    server.onChange = () => {
      server.status = twoDisks();
    };
    await page.getByRole("button", { name: "Check again" }).click();
    await expect(page.getByText("The second disk isn't there")).toHaveCount(0);
    await expect(page.getByText("3.03 TiB of 3.91 TiB")).toBeVisible();
    expect(server.asked).toEqual(["look", "look"]);
  });

  test("its recordings can be given up", async ({ frigateApp }) => {
    // there's a new one in its place already
    const server = new DiskServer(lostDisk({ is_usable: true }), inUtc());
    const { page } = await open(frigateApp, server);
    await expect(page.getByText("This is another disk")).toBeVisible();

    const dialog = page.getByRole("alertdialog", {
      name: "Give up the recordings on that disk?",
    });
    await page.getByRole("button", { name: "It's gone for good…" }).click();
    await expect(dialog).toContainText("Jun 13 – Jul 13 (800 GiB)");
    await dialog.getByRole("button", { name: "Cancel" }).click();
    await expect(dialog).toHaveCount(0);
    expect(server.asked).toEqual([]);

    server.onChange = () => {
      server.status = emptyDisk();
    };
    await page.getByRole("button", { name: "It's gone for good…" }).click();
    await dialog.getByRole("button", { name: "Give them up" }).click();
    await expect(page.getByText("None yet")).toBeVisible();
    await expect(page.getByText("Ready. No recording is old")).toBeVisible();
    expect(server.asked).toEqual(["forget"]);
  });

  test("one of another Frigate isn't touched without asking", async ({
    frigateApp,
  }) => {
    const { second } = emptyDisk();
    const server = new DiskServer(
      emptyDisk({ problem: "foreign", second: { ...second!, space: null } }),
      inUtc(),
    );
    const { page } = await open(frigateApp, server);
    await expect(page.getByText("Another Frigate uses this")).toBeVisible();
    // nothing is lost
    await expect(page.getByRole("button", { name: /gone/ })).toHaveCount(0);

    server.onChange = () => {
      server.status = emptyDisk();
    };
    await page.getByRole("button", { name: "Take it over…" }).click();
    await page
      .getByRole("alertdialog", { name: "Take over this disk?" })
      .getByRole("button", { name: "Take it over" })
      .click();
    await expect(page.getByText("Another Frigate uses this")).toHaveCount(0);
    expect(server.asked).toEqual(["take_over"]);
  });
});
