/**
 * One connection to a camera for everything: new cameras get it by themselves, others
 * with a click.
 */
import type { Page } from "@playwright/test";
import { test, expect, type FrigateApp } from "../../fixtures/frigate-test";
import {
  goToStreams,
  MAIN,
  mockStreamSearch,
  startWizard,
} from "../../helpers/stream-search";

const DIRECT = "rtsp://admin:pw@10.0.0.50:554/stream1";
const SHARED = "rtsp://127.0.0.1:8554/garage";

const inputs = (path: string) => ({
  ffmpeg: { inputs: [{ path, roles: ["record", "detect"] }] },
});

async function openCameras(app: FrigateApp, garage = SHARED) {
  await app.installDefaults({
    config: {
      cameras: {
        front_door: inputs(DIRECT),
        backyard: inputs(SHARED),
        garage: inputs(garage),
      },
    },
  });
  await app.page.route("**/api/config/raw_paths", (route) =>
    route.fulfill({ json: {} }),
  );
  await app.goto("/settings?page=cameraManagement");
}

test.describe("Existing cameras @high @mobile", () => {
  test("can be changed to one connection", async ({ frigateApp }) => {
    const { page } = frigateApp;
    const asked: string[] = [];
    await openCameras(frigateApp);
    const button = page.getByRole("button", { name: /^Use one connection/ });
    await expect(button).toHaveCount(1);
    await expect(button).toHaveAccessibleName(
      "Use one connection for Front Door",
    );
    await page.route("**/api/front_door/one_connection", async (route) => {
      asked.push(route.request().method());
      await allShared(frigateApp);
      return route.fulfill({ json: { success: true } });
    });
    await button.click();
    await expect(
      page.getByText("Front Door now has one connection for everything."),
    ).toBeVisible();
    await expect(button).toHaveCount(0);
    expect(asked).toEqual(["POST"]);
  });

  test("all have one, so there's nothing to show", async ({ frigateApp }) => {
    await allShared(frigateApp);
    await frigateApp.goto("/settings?page=cameraManagement");
    await expect(
      frigateApp.page.getByRole("heading", { name: /Manage Cameras/i }),
    ).toBeVisible();
    await expect(
      frigateApp.page.getByRole("button", { name: /^Use one connection/ }),
    ).toHaveCount(0);
  });
});

test.describe("A camera that can't do it @high @mobile", () => {
  test.use({ expectedErrors: [/502/] });

  test("stays as it was, and says so", async ({ frigateApp }) => {
    const { page } = frigateApp;
    await openCameras(frigateApp);
    await page.route("**/api/front_door/one_connection", (route) =>
      route.fulfill({
        status: 502,
        json: { success: false, message: "No video", code: "no_video" },
      }),
    );
    const button = page.getByRole("button", { name: /^Use one connection/ });
    await button.click();
    await expect(
      page.getByText("everything stays as it was", { exact: false }),
    ).toBeVisible();
    await expect(button).toBeEnabled();
  });
});

async function allShared(app: FrigateApp) {
  await app.installDefaults({
    config: {
      cameras: {
        front_door: inputs(SHARED),
        backyard: inputs(SHARED),
        garage: inputs(SHARED),
      },
    },
  });
}

test.describe("A new camera @high @mobile", () => {
  test("gets one connection, told to go2rtc first", async ({ frigateApp }) => {
    const { page } = frigateApp;
    // ffmpeg takes this password as it is, but go2rtc doesn't
    const url = "rtsp://admin:p#w%1@10.0.0.60:554/stream1";
    const { saved, told } = await addCamera(frigateApp, page, url, false);
    const escaped = "rtsp://admin:p%23w%251@10.0.0.60:554/stream1";
    expect(told).toContainEqual(["shed", [escaped]]);
    expect(saved).toHaveLength(1);
    const [{ config_data: data }] = saved;
    expect(data.go2rtc!.streams.shed).toEqual([escaped]);
    expect(data.cameras.shed.ffmpeg.inputs[0].path).toBe(
      "rtsp://127.0.0.1:8554/shed",
    );
  });

  test("has its own ones if somebody wants that", async ({ frigateApp }) => {
    const { page } = frigateApp;
    const { saved } = await addCamera(frigateApp, page, DIRECT, true);
    expect(saved).toHaveLength(1);
    expect(saved[0].config_data.cameras.shed.ffmpeg.inputs[0].path).toBe(
      DIRECT,
    );
  });
});

type Saved = {
  config_data: {
    cameras: Record<string, { ffmpeg: { inputs: { path: string }[] } }>;
    go2rtc?: { streams: Record<string, string[]> };
  };
};

/** Go through the whole wizard. */
async function addCamera(
  app: FrigateApp,
  page: Page,
  url: string,
  isDirect: boolean,
) {
  const saved: Saved[] = [];
  const told: [string | null, string[]][] = [];
  await openCameras(app);
  await mockStreamSearch(page, { streams: [{ ...MAIN, url }] });
  await page.route("**/api/go2rtc/streams/**", (route) => {
    const { pathname, searchParams } = new URL(route.request().url());

    if (route.request().method() === "PUT") {
      told.push([pathname.split("/").pop()!, searchParams.getAll("src")]);
    }

    return route.fulfill({ json: {} });
  });
  await page.route("**/api/config/set", (route) => {
    saved.push(route.request().postDataJSON());
    return route.fulfill({ json: { success: true, require_restart: false } });
  });

  const dialog = await startWizard(page, "shed", "10.0.0.60");
  await goToStreams(dialog);
  const next = dialog.getByRole("button", { name: /^Next$/i });
  const share = dialog.getByRole("switch", { name: /connections/i });
  await expect(share).toBeChecked();

  if (isDirect) {
    await share.click();
  }

  await next.click();
  const save = dialog.getByRole("button", { name: /Save New Camera/i });
  await expect(save).toBeEnabled({ timeout: 15_000 });
  await save.click();
  await expect.poll(() => saved.length, { timeout: 15_000 }).toBe(1);
  return { saved, told };
}
