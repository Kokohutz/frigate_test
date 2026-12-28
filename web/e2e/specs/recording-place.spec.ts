/**
 * Where footage is saved -- MEDIUM tier.
 *
 * System > Storage says in which folder, and lets admins choose another disk or type a
 * folder, which the server checks first. It says so if that needs a restart, if there's
 * a problem with the folder, and where earlier footage still is.
 */
import { test, expect, type FrigateApp } from "../fixtures/frigate-test";
import {
  BIG,
  PlaceServer,
  STANDARD,
  bigPlace,
  place,
  standardPlace,
} from "../helpers/recording-place";

async function open(app: FrigateApp, server: PlaceServer) {
  const { page } = app;
  await server.install(page);
  await app.goto("/system#storage");
  const card = page.getByRole("region", { name: "Where footage is saved" });
  await expect(card).toBeVisible();
  return { page, card };
}

async function openDialog(
  app: FrigateApp,
  server: PlaceServer,
  text = `New footage is saved in ${server.status.path}`,
) {
  const { page, card } = await open(app, server);
  await expect(card).toContainText(text);
  await card.getByRole("button", { name: "Change folder" }).click();
  const dialog = page.getByRole("dialog", { name: "Where footage is saved" });
  await expect(dialog).toBeVisible();
  return {
    page,
    card,
    dialog,
    save: dialog.getByRole("button", { name: "Save" }),
  };
}

/** Whether something sticks out to the side. */
async function sticksOut(app: FrigateApp) {
  return app.page.evaluate(() =>
    [
      document.documentElement,
      ...document.querySelectorAll('[role="dialog"], section'),
    ].some((element) => element.scrollWidth > element.clientWidth + 1),
  );
}

test.describe("where footage is saved @medium @mobile", () => {
  test("chooses another disk and restarts", async ({ frigateApp }) => {
    const server = new PlaceServer();
    const { page, card, dialog, save } = await openDialog(
      frigateApp,
      server,
      "70 GiB free of 250 GiB",
    );
    await expect(
      dialog.getByRole("radio", { name: "Standard folder" }),
    ).toBeChecked();
    // nothing to save yet
    await expect(save).toBeDisabled();

    await dialog.getByRole("radio", { name: "Another disk" }).click();
    await expect(dialog.getByRole("status")).toContainText("3.03 TiB");
    expect(await sticksOut(frigateApp)).toBe(false);
    await save.click();

    const restart = page.getByRole("alertdialog");
    await expect(restart).toBeVisible();
    expect(server.saved).toEqual([BIG]);
    await restart.getByRole("button", { name: "Cancel" }).click();
    await expect(card).toContainText(
      `Once Frigate starts again, new footage goes to ${BIG}.`,
    );
    await card.getByRole("button", { name: "Restart now" }).click();
    await expect(restart).toBeVisible();
  });

  test("checks a folder that somebody types", async ({ frigateApp }) => {
    const server = new PlaceServer();
    server.checks["/mnt/typo"] = { problem: "not_found", space: null };
    const { dialog, save } = await openDialog(frigateApp, server);
    await dialog.getByRole("radio", { name: "Another folder" }).click();
    await expect(save).toBeDisabled();
    const field = dialog.getByRole("textbox", { name: "Another folder" });
    await field.fill("/mnt/typo");
    await expect(dialog.getByRole("status")).toContainText(
      "There's no such folder in the container",
    );
    await expect(save).toBeDisabled();
    await field.fill("/media/disk2/cameras");
    await expect(save).toBeEnabled();
    await field.press("Enter");
    await expect.poll(() => server.saved).toEqual(["/media/disk2/cameras"]);
  });

  test("goes back to the standard folder", async ({ frigateApp }) => {
    const server = new PlaceServer(bigPlace());
    const { dialog, save } = await openDialog(
      frigateApp,
      server,
      `150 GiB of earlier footage is in ${STANDARD}. It stays there`,
    );
    await expect(
      dialog.getByRole("radio", { name: "Another disk" }),
    ).toBeChecked();
    await dialog.getByRole("radio", { name: "Standard folder" }).click();
    await save.click();
    await expect.poll(() => server.saved).toEqual([""]);
  });

  test("says why footage can't go to the folder", async ({ frigateApp }) => {
    const server = new PlaceServer(
      standardPlace({
        chosen: BIG,
        problem: "missing",
        places: [place(STANDARD), place(BIG, { is_away: true, space: null })],
      }),
    );
    const { card } = await open(frigateApp, server);
    await expect(card.getByRole("status")).toContainText(
      `You chose ${BIG}, but Frigate can't save there. The disk isn't there.`,
    );
    await expect(card).toContainText("which isn't connected now");
    expect(await sticksOut(frigateApp)).toBe(false);
  });

  test("a very long folder stays inside", async ({ frigateApp }) => {
    const long = `/media/${"a-very-long-folder-name".repeat(6)}`;
    const server = new PlaceServer(
      bigPlace({ path: long, chosen: long, places: [place(long)] }),
    );
    const { dialog } = await openDialog(frigateApp, server);
    await expect(dialog.getByRole("textbox")).toHaveValue(long);
    expect(await sticksOut(frigateApp)).toBe(false);
  });

  test("says so if it can't be saved", async ({ frigateApp }) => {
    const server = new PlaceServer();
    server.refusal = "New and older recordings can't both go there";
    const { page, dialog, save } = await openDialog(frigateApp, server);
    await dialog.getByRole("radio", { name: "Another disk" }).click();
    await save.click();
    await expect(page.getByText(server.refusal)).toBeVisible();
    await expect(dialog).toBeVisible();
    await expect(save).toBeEnabled();
  });
});
