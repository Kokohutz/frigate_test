/**
 * Looking for cameras in the first step of the wizard, so that nobody has to know their
 * addresses. A stand-in takes the place of frigate/camera_finder, which has tests of
 * its own.
 */
import type { Locator, Page } from "@playwright/test";
import { test, expect, type FrigateApp } from "../../fixtures/frigate-test";
import type {
  FoundCamera,
  FoundCameras,
} from "../../../src/types/cameraFinder";

const NOTHING: FoundCamera = {
  host: "",
  name: null,
  model: null,
  make: null,
  onvif_port: null,
  rtsp_port: null,
  added: [],
};
const HIKVISION: FoundCamera = {
  host: "192.168.1.21",
  name: "HIKVISION DS-2CD2143G2-I",
  model: "DS-2CD2143G2-I",
  make: "hikvision",
  onvif_port: 8000,
  rtsp_port: 554,
  added: [],
};
const TAPO: FoundCamera = {
  ...NOTHING,
  host: "192.168.1.22",
  name: "Tapo C200",
  model: "C200",
  make: "tplink",
  onvif_port: 2020,
  rtsp_port: 554,
};
const CLOSED_TAPO: FoundCamera = {
  ...NOTHING,
  host: "192.168.1.23",
  make: "tplink",
};
const CLOSED_REOLINK: FoundCamera = {
  ...NOTHING,
  host: "192.168.1.24",
  make: "reolink",
};
const DAHUA: FoundCamera = {
  ...NOTHING,
  host: "192.168.1.25",
  make: "dahua",
  rtsp_port: 554,
};
const UNKNOWN: FoundCamera = {
  ...NOTHING,
  host: "192.168.1.26",
  rtsp_port: 8554,
  added: ["front_door"],
};
const FOUND: FoundCameras = {
  cameras: [HIKVISION, TAPO, CLOSED_TAPO, CLOSED_REOLINK, DAHUA, UNKNOWN],
  networks: ["192.168.1.0/24"],
};

type Answer = FoundCameras | { status: number; message: string };

/** Open the wizard, and note where somebody wants to look. */
async function openWizard(app: FrigateApp, answers: Answer[]) {
  const { page } = app;
  const asked: unknown[] = [];
  await page.route("**/api/config/raw_paths", (route) =>
    route.fulfill({ json: {} }),
  );
  await page.route("**/api/cameras/find", (route) => {
    asked.push(route.request().postDataJSON());
    const answer = answers.length > 1 ? answers.shift()! : answers[0];
    return route.fulfill(
      "status" in answer
        ? { status: answer.status, json: { message: answer.message } }
        : { json: answer },
    );
  });
  await app.goto("/settings?page=cameraManagement");
  await page.getByRole("button", { name: /Add New Camera/i }).click();
  const dialog = page.getByRole("dialog");
  await expect(dialog).toBeVisible();
  return { dialog, asked };
}

const look = (dialog: Locator) =>
  dialog.getByRole("button", { name: "Look for cameras" }).click();
const rowsOf = (dialog: Locator) =>
  dialog.getByRole("list", { name: "Cameras that were found" });

/** Nothing sticks out of the wizard. */
async function expectToFit(dialog: Locator) {
  expect(
    await dialog.evaluate((element) => {
      const { left, right } = element.getBoundingClientRect();
      return [...element.querySelectorAll("*")]
        .filter((child) => {
          const box = child.getBoundingClientRect();
          return (
            box.width > 0 && (box.left < left - 1 || box.right > right + 1)
          );
        })
        .map((child) => child.outerHTML.slice(0, 120));
    }),
  ).toEqual([]);
}

test.describe("Camera finder @medium @mobile", () => {
  test("finds cameras and tells what they are", async ({ frigateApp }) => {
    const { dialog, asked } = await openWizard(frigateApp, [FOUND]);
    // nobody has to use it
    await expect(rowsOf(dialog)).toHaveCount(0);
    expect(asked).toEqual([]);

    await look(dialog);
    const rows = rowsOf(dialog).getByRole("button");
    await expect(rows).toHaveCount(6);
    await expect(rows.nth(0)).toHaveText(
      "HIKVISION DS-2CD2143G2-I192.168.1.21",
    );
    await expect(rows.nth(1)).toHaveText("Tapo C200192.168.1.22");
    await expect(rows.nth(2)).toContainText("TP-Link (Tapo, VIGI)");
    await expect(rows.nth(4)).toContainText("Dahua");
    await expect(rows.nth(5)).toContainText("Camera without a name");
    await expect(rows.nth(5)).toContainText("Already added as Front Door");
    await expect(dialog.getByText("Searched 192.168.1.0/24.")).toBeVisible();
    await expectToFit(dialog);
  });

  test("fills in what's known about the chosen one", async ({ frigateApp }) => {
    const { dialog } = await openWizard(frigateApp, [FOUND]);
    await look(dialog);

    await dialog.getByRole("button", { name: /HIKVISION/ }).click();
    await expect(dialog.getByPlaceholder("192.168.1.100")).toHaveValue(
      "192.168.1.21",
    );
    await expect(dialog.getByPlaceholder("80", { exact: true })).toHaveValue(
      "8000",
    );
    // that's what is missing
    await expect(dialog.getByPlaceholder(/front_door/i)).toBeFocused();

    // this one can't tell where its video is, but its make is known
    await dialog.getByRole("button", { name: /Dahua/ }).click();
    await expect(dialog.getByLabel("Manual selection")).toBeChecked();
    await expect(dialog.getByRole("combobox")).toContainText("Dahua");
    await expect(dialog.getByPlaceholder("192.168.1.100")).toHaveValue(
      "192.168.1.25",
    );

    await dialog.getByRole("button", { name: /without a name/ }).click();
    await expect(dialog.getByRole("combobox")).toContainText("Other");
    await expect(
      dialog.getByPlaceholder("rtsp://username:password@host:port/path"),
    ).toHaveValue("rtsp://192.168.1.26:8554/");

    // typing another address is still possible
    await expect(
      dialog.getByRole("button", { name: /without a name/ }),
    ).toHaveAttribute("aria-pressed", "true");
  });

  test("explains what a Tapo needs", async ({ frigateApp }) => {
    const { dialog } = await openWizard(frigateApp, [FOUND]);
    await look(dialog);

    await dialog.getByRole("button", { name: /Tapo C200/ }).click();
    await expect(dialog.getByPlaceholder("80", { exact: true })).toHaveValue(
      "2020",
    );
    await expect(
      dialog.getByText("not the one of your Tapo app"),
    ).toBeVisible();

    await dialog.getByRole("button", { name: /192\.168\.1\.23/ }).click();
    await expect(dialog.getByText("Third-Party Compatibility")).toBeVisible();
    await expect(dialog.getByText("not the one of your Tapo app")).toBeHidden();
    await expectToFit(dialog);

    await dialog.getByRole("button", { name: /192\.168\.1\.24/ }).click();
    await expect(dialog.getByText("Turn on RTSP and ONVIF")).toBeVisible();
    await expect(dialog.getByText("Third-Party Compatibility")).toBeHidden();
  });

  test("looks somewhere else if there's nothing", async ({ frigateApp }) => {
    const { dialog, asked } = await openWizard(frigateApp, [
      { cameras: [], networks: ["192.168.1.0/24"] },
      { cameras: [TAPO], networks: ["192.168.20.0/24"] },
    ]);
    await look(dialog);
    await expect(
      dialog.getByText("No cameras were found in 192.168.1.0/24."),
    ).toBeVisible();

    await dialog
      .getByRole("button", { name: "Search another network" })
      .click();
    const address = dialog.getByLabel("Address of any device there");
    const search = dialog.getByRole("button", { name: "Search", exact: true });
    await expect(search).toBeDisabled();
    await address.fill("camera.local");
    await expect(search).toBeDisabled();
    await address.fill("192.168.20.7");
    await address.press("Enter");

    await expect(rowsOf(dialog).getByRole("button")).toHaveCount(1);
    expect(asked).toEqual([{}, { network: "192.168.20.7" }]);
    // it didn't go on to the next step
    await expect(address).toBeVisible();
    await expectToFit(dialog);
  });

  test("says why it didn't work", async ({ frigateApp }) => {
    frigateApp.page.on("console", () => {});
    const { dialog } = await openWizard(frigateApp, [
      { status: 500, message: "Nobody is at home" },
      FOUND,
    ]);
    await look(dialog);
    await expect(
      frigateApp.page.getByText("The search failed: Nobody is at home"),
    ).toBeVisible();
    // one can try again
    await look(dialog);
    await expect(rowsOf(dialog).getByRole("button")).toHaveCount(6);
  });

  test("makes the second camera easier than the first", async ({
    frigateApp,
  }) => {
    const { page } = frigateApp;
    const { dialog, asked } = await openWizard(frigateApp, [FOUND]);
    await mockCamera(page);
    await look(dialog);

    await dialog.getByRole("button", { name: /HIKVISION/ }).click();
    await dialog.getByPlaceholder(/front_door/i).fill("Drive");
    await dialog.getByPlaceholder("Optional").first().fill("viewer");
    await dialog.getByPlaceholder("Optional").last().fill("made-up");
    await dialog.getByRole("button", { name: /^Continue$/i }).click();

    const next = dialog.getByRole("button", { name: /^Next$/i });
    await expect(next).toBeEnabled({ timeout: 10_000 });
    await next.click();
    await dialog.getByRole("button", { name: /Test Connection/i }).click();
    await expect(dialog.getByText("Connected", { exact: true })).toBeVisible();
    await next.click();
    const save = dialog.getByRole("button", { name: /Save New Camera/i });
    await expect(save).toBeEnabled({ timeout: 15_000 });
    await save.click();
    await expect(dialog).toBeHidden({ timeout: 15_000 });

    // what was found is still there, without looking again
    await page.getByRole("button", { name: /Add New Camera/i }).click();
    await expect(
      dialog.getByRole("button", { name: /HIKVISION/ }),
    ).toContainText("Already added as");
    expect(asked).toHaveLength(1);

    await dialog.getByRole("button", { name: /Tapo C200/ }).click();
    await dialog.getByRole("button", { name: /^Same login as/ }).click();
    await expect(dialog.getByPlaceholder("Optional").first()).toHaveValue(
      "viewer",
    );
    await expect(dialog.getByPlaceholder("Optional").last()).toHaveValue(
      "made-up",
    );
    await expect(
      dialog.getByRole("button", { name: /^Same login as/ }),
    ).toHaveCount(0);
  });
});

/** Plays a camera that tells where its video is. */
async function mockCamera(page: Page) {
  const uri = `rtsp://viewer:made-up@${HIKVISION.host}:554/stream1`;
  await page.route("**/api/onvif/probe**", (route) =>
    route.fulfill({
      json: {
        success: true,
        host: HIKVISION.host,
        port: 8000,
        profiles_count: 1,
        ptz_supported: false,
        rtsp_candidates: [
          { source: "GetStreamUri", profile_token: "profile_1", uri },
        ],
      },
    }),
  );
  await page.route("**/api/ffprobe**", (route) =>
    route.fulfill({
      json: [
        {
          return_code: 0,
          stderr: [],
          stdout: {
            streams: [
              {
                codec_type: "video",
                codec_name: "h264",
                width: 1920,
                height: 1080,
                avg_frame_rate: "15/1",
              },
            ],
          },
        },
      ],
    }),
  );
  await page.route("**/api/config/set", (route) =>
    route.fulfill({ json: { success: true, require_restart: false } }),
  );
}
