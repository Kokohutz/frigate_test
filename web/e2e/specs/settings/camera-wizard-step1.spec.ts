/**
 * Add-camera wizard - an address and a login are all it takes. Which streams there are,
 * and what each is good for, comes out by itself.
 */

import { test, expect, type FrigateApp } from "../../fixtures/frigate-test";
import {
  goToStreams,
  HOST,
  MAIN,
  mockStreamSearch,
  startWizard,
  SUB,
} from "../../helpers/stream-search";

const ADDRESS_ERROR = "That's not an address.";

async function openCameras(app: FrigateApp) {
  const { page } = app;
  // not in the default mock; unmocked it 500s and trips the error collector
  await page.route("**/api/config/raw_paths", (route) =>
    route.fulfill({ json: {} }),
  );
  await app.goto("/settings?page=cameraManagement");
  await expect(
    page.getByRole("heading", { name: /Manage Cameras/i }),
  ).toBeVisible();
}

test.describe("Camera wizard search @medium @mobile", () => {
  test.beforeEach(async ({ frigateApp }) => openCameras(frigateApp));

  test("only goes on with something that is an address", async ({
    frigateApp,
  }) => {
    const { page } = frigateApp;
    const asked = await mockStreamSearch(page, { streams: [MAIN] });
    const dialog = await startWizard(page, "yard", "not an address");
    const address = dialog.getByPlaceholder(HOST);
    const next = dialog.getByRole("button", { name: /^Continue$/i });
    await expect(dialog.getByText(ADDRESS_ERROR)).toBeVisible();

    for (const wrong of ["10.0.0.5:0", "10.0.0.5:70000", "ftp://10.0.0.5/a"]) {
      await address.fill(wrong);
      await next.click();
      await expect(dialog.getByText(ADDRESS_ERROR)).toBeVisible();
    }

    expect(asked).toEqual([]);
    await address.fill("10.0.0.5:8554");
    await next.click();
    await expect(address).toBeHidden();
    expect(asked).toEqual([{ host: "10.0.0.5", user: "", password: "" }]);
  });

  test("takes the whole address of a stream too", async ({ frigateApp }) => {
    const { page } = frigateApp;
    const url = "rtsp://10.0.0.5:8554/live?a=b";
    const asked = await mockStreamSearch(page, { streams: [MAIN] });
    const dialog = await startWizard(page, "yard", "nothing yet");
    await dialog.getByPlaceholder(HOST).fill(url);
    await dialog.getByPlaceholder("Optional").first().fill("admin");
    await dialog.getByPlaceholder("Optional").last().fill("p@w");
    await dialog.getByPlaceholder("Optional").last().press("Enter");
    await expect.poll(() => asked).toHaveLength(1);
    expect(asked[0].url).toBe("rtsp://admin:p@w@10.0.0.5:8554/live?a=b");
  });

  test("finds the streams and what each is good for", async ({
    frigateApp,
  }) => {
    const { page } = frigateApp;
    const asked = await mockStreamSearch(page, {
      camera: { manufacturer: "Acme", model: "Dome 4K" },
      streams: [MAIN, SUB],
    });
    const dialog = await startWizard(page);
    const rows = dialog
      .getByRole("list", { name: "Streams that work" })
      .getByRole("listitem");
    await expect(rows).toHaveCount(2);
    await expect(rows.first()).toContainText("3840 × 2160");
    await expect(rows.first()).toContainText("15 FPS");
    await expect(rows.first()).toContainText("with sound");
    await expect(rows.first()).toContainText("Recording");
    await expect(rows.last()).toContainText("no sound");
    await expect(rows.last()).toContainText("Detection");
    await expect(dialog.getByText("2 streams work.")).toBeVisible();
    await expect(dialog.getByText("Acme Dome 4K")).toBeVisible();
    await expect(
      dialog.getByRole("img", { name: "test_camera" }),
    ).toBeVisible();
    // nobody is asked how to look for them
    await expect(dialog.getByRole("radio")).toHaveCount(0);

    await goToStreams(dialog);
    await expect(dialog.getByText("Connected", { exact: true })).toHaveCount(2);

    // it doesn't look again for somebody who goes back
    await dialog.getByRole("button", { name: /^Back$/i }).click();
    await expect(rows).toHaveCount(2);
    expect(asked).toHaveLength(1);

    // but it does for another address
    await dialog.getByRole("button", { name: /^Back$/i }).click();
    await expect(dialog.getByPlaceholder(HOST)).toHaveValue(HOST);
    await dialog.getByPlaceholder(HOST).fill("10.0.0.9");
    await dialog.getByRole("button", { name: /^Continue$/i }).click();
    await expect.poll(() => asked).toHaveLength(2);
  });

  const TROUBLES = [
    ["unreachable", "Nobody answers at this address."],
    ["login_needed", "The camera wants its username"],
    ["refused", "The camera doesn't take this login."],
    ["no_video", "its video wasn't found"],
  ] as const;

  for (const [trouble, text] of TROUBLES) {
    test(`says what to do: ${trouble}`, async ({ frigateApp }) => {
      const { page } = frigateApp;
      await mockStreamSearch(
        page,
        { trouble, make: "tplink" },
        { streams: [MAIN] },
      );
      const dialog = await startWizard(page);
      await expect(dialog.getByText(text)).toBeVisible();
      await expect(
        dialog.getByText("not the one of your Tapo app"),
      ).toHaveCount(
        trouble === "refused" || trouble === "login_needed" ? 1 : 0,
      );
      if (trouble === "refused" || trouble === "login_needed") {
        // the same login once more wouldn't help
        await expect(
          dialog.getByRole("button", { name: "Try again" }),
        ).toHaveCount(0);
        await dialog.getByRole("button", { name: "Enter the login" }).click();
        await dialog.getByPlaceholder("Optional").first().fill("admin");
        await dialog.getByPlaceholder("Optional").last().fill("pw");
        await dialog.getByRole("button", { name: /^Continue$/i }).click();
      } else {
        await expect(
          dialog.getByRole("button", { name: "Change the address" }),
        ).toBeVisible();
        await dialog.getByRole("button", { name: "Try again" }).click();
      }

      await expect(dialog.getByText("One stream works.")).toBeVisible();
      await expect(
        dialog.getByRole("button", { name: /^Continue$/i }),
      ).toBeEnabled();
    });
  }
});

test.describe("Camera wizard without a server @medium", () => {
  test.use({ expectedErrors: [/50\d/] });

  test("says that the connection was lost", async ({ frigateApp }) => {
    await openCameras(frigateApp);
    await frigateApp.page.route("**/api/cameras/streams", (route) =>
      route.fulfill({ status: 502 }),
    );
    const dialog = await startWizard(frigateApp.page);
    await expect(dialog.getByText("The connection to Frigate")).toBeVisible();
  });
});
