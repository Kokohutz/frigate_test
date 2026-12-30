/**
 * Add-camera wizard - Apple/HEVC compatibility switch on Step 3.
 *
 * It writes the camera-level `ffmpeg.apple_compatibility` and starts on for
 * Apple browsers. That default is user-agent driven, so the second describe
 * pins an explicit Safari and Chrome UA instead of relying on the project's
 * own.
 *
 * The save tests drive Step 4, which registers go2rtc streams and renders MSE
 * previews; they mock those and assert only the captured config/set body.
 */

import { test, expect } from "../../fixtures/frigate-test";
import type { Page, Locator } from "@playwright/test";
import {
  goToStreams,
  MAIN,
  mockStreamSearch,
  startWizard,
  SUB,
} from "../../helpers/stream-search";

const MAIN_URI = "rtsp://admin:pw@192.168.1.100:554/stream1";
const SUB_URI = "rtsp://admin:pw@192.168.1.100:554/stream2";

const SAFARI_UA =
  "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.0 Safari/605.1.15";
const CHROME_UA =
  "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36";

const APPLE_TITLE = "Improve playback on Apple devices";

function ffprobeJson(codec: string) {
  return [
    {
      return_code: 0,
      stderr: [],
      stdout: {
        streams: [
          {
            codec_type: "video",
            codec_name: codec,
            width: 1920,
            height: 1080,
            avg_frame_rate: "15/1",
          },
          { codec_type: "audio", codec_name: "aac" },
        ],
      },
    },
  ];
}

/** Mock ffprobe per stream URL; a null codec makes that probe fail. */
async function mockFfprobe(
  page: Page,
  codecByUri: Record<string, string | null>,
) {
  await page.route("**/api/ffprobe**", (route) => {
    const paths = new URL(route.request().url()).searchParams.get("paths");
    const match = Object.keys(codecByUri).find((uri) => paths?.includes(uri));
    const codec = match ? codecByUri[match] : null;
    return route.fulfill({
      json: codec
        ? ffprobeJson(codec)
        : [{ return_code: 1, stderr: ["probe failed"], stdout: "" }],
    });
  });
}

/** Open the wizard and drive it to the streams, which have these codecs. */
async function gotoStep3(page: Page, main: string, sub?: string) {
  await mockStreamSearch(page, {
    streams: [
      { ...MAIN, url: MAIN_URI, video: main },
      ...(sub ? [{ ...SUB, url: SUB_URI, video: sub }] : []),
    ],
  });
  const dialog = await startWizard(page, "hevc_test_camera");
  await goToStreams(dialog);
  return dialog;
}

/** The role toggle for `role` on the nth stream card (0-based). */
function roleSwitch(dialog: Locator, role: string, streamIndex = 0) {
  return dialog
    .locator("span.capitalize", { hasText: new RegExp(`^${role}$`) })
    .nth(streamIndex)
    .locator("xpath=..")
    .getByRole("switch");
}

/** Run "Test Connection" on the nth stream card and wait for it to fail. */
async function failStream(dialog: Locator, streamIndex: number) {
  await dialog
    .getByRole("button", { name: /Test Connection/i })
    .nth(streamIndex)
    .click();
  await expect(dialog.getByText("Test Failed", { exact: true })).toBeVisible();
}

function appleSwitch(dialog: Locator) {
  return dialog
    .locator("div.items-start.justify-between", { hasText: APPLE_TITLE })
    .getByRole("switch");
}

async function openCameraManagement(frigateApp: {
  page: Page;
  goto: (path: string) => Promise<void>;
}) {
  // not in the default mock; unmocked it 500s and trips the error collector
  await frigateApp.page.route("**/api/config/raw_paths", (route) =>
    route.fulfill({ json: {} }),
  );
  await frigateApp.goto("/settings?page=cameraManagement");
  await expect(
    frigateApp.page.getByRole("heading", { name: /Manage Cameras/i }),
  ).toBeVisible();
}

test.describe("Camera wizard Apple compatibility @medium @mobile", () => {
  test.beforeEach(async ({ frigateApp }) => {
    await openCameraManagement(frigateApp);
  });

  test("appears only while an H.265 stream is recorded", async ({
    frigateApp,
  }) => {
    const dialog = await gotoStep3(frigateApp.page, "hevc");
    await expect(roleSwitch(dialog, "record")).toBeChecked();
    await expect(dialog.getByText(APPLE_TITLE)).toBeVisible();

    // detecting things in it is no problem
    await roleSwitch(dialog, "record").click();
    await expect(roleSwitch(dialog, "detect")).toBeChecked();
    await expect(dialog.getByText(APPLE_TITLE)).toHaveCount(0);
  });

  test("stays hidden for an H.264 record stream", async ({ frigateApp }) => {
    // what isn't recorded doesn't matter
    const dialog = await gotoStep3(frigateApp.page, "h264", "hevc");
    await expect(dialog.getByText(APPLE_TITLE)).toHaveCount(0);
  });

  test("appears for an H.265 record_sub stream", async ({ frigateApp }) => {
    const dialog = await gotoStep3(frigateApp.page, "h264", "hevc");
    await roleSwitch(dialog, "record_sub", 1).click();
    await expect(dialog.getByText(APPLE_TITLE)).toBeVisible();
  });

  test("renders once when only one recording stream is H.265", async ({
    frigateApp,
  }) => {
    const dialog = await gotoStep3(frigateApp.page, "hevc", "h264");
    await roleSwitch(dialog, "record_sub", 1).click();

    // ffmpeg drops the tag on the H.264 output, so the H.265 one still wins
    await expect(dialog.getByText(APPLE_TITLE)).toHaveCount(1);
  });

  test("stays visible when another recording stream fails to probe", async ({
    frigateApp,
  }) => {
    await mockFfprobe(frigateApp.page, { [SUB_URI]: null });
    const dialog = await gotoStep3(frigateApp.page, "hevc", "h264");
    await roleSwitch(dialog, "record_sub", 1).click();
    await failStream(dialog, 1);
    await expect(dialog.getByText(APPLE_TITLE)).toHaveCount(1);
  });
});

test.describe("Camera wizard Apple compatibility default @medium @mobile", () => {
  test.describe("on an Apple browser", () => {
    test.use({ userAgent: SAFARI_UA });

    test.beforeEach(async ({ frigateApp }) => {
      await openCameraManagement(frigateApp);
    });

    test("starts on for an H.265 record stream and is saved", async ({
      frigateApp,
    }) => {
      const ffmpeg = await saveHevcCamera(frigateApp.page, {
        startsOn: true,
        toggle: false,
      });
      expect(ffmpeg.apple_compatibility).toBe(true);
    });

    test("can still be turned off, which omits it from the save", async ({
      frigateApp,
    }) => {
      const ffmpeg = await saveHevcCamera(frigateApp.page, {
        startsOn: true,
        toggle: true,
      });
      expect(ffmpeg).not.toHaveProperty("apple_compatibility");
    });
  });

  test.describe("on a non-Apple browser", () => {
    test.use({ userAgent: CHROME_UA });

    test.beforeEach(async ({ frigateApp }) => {
      await openCameraManagement(frigateApp);
    });

    test("starts off and is omitted so the global applies", async ({
      frigateApp,
    }) => {
      const ffmpeg = await saveHevcCamera(frigateApp.page, {
        startsOn: false,
        toggle: false,
      });
      expect(ffmpeg).not.toHaveProperty("apple_compatibility");
    });

    test("can be turned on, which writes it at camera level", async ({
      frigateApp,
    }) => {
      const ffmpeg = await saveHevcCamera(frigateApp.page, {
        startsOn: false,
        toggle: true,
      });
      expect(ffmpeg.apple_compatibility).toBe(true);
    });
  });
});

/**
 * Drive the whole wizard for an H.265 record stream, asserting the switch's
 * starting state and optionally toggling it, then return the `ffmpeg` section
 * of the camera that config/set received.
 */
async function saveHevcCamera(
  page: Page,
  { startsOn, toggle }: { startsOn: boolean; toggle: boolean },
) {
  const saved: Record<string, unknown>[] = [];
  await page.route("**/api/config/set", (route) => {
    saved.push(route.request().postDataJSON());
    return route.fulfill({ json: { success: true, require_restart: false } });
  });

  const dialog = await gotoStep3(page, "hevc");

  await expect(appleSwitch(dialog)).toBeChecked({ checked: startsOn });
  if (toggle) {
    await appleSwitch(dialog).click();
    await expect(appleSwitch(dialog)).toBeChecked({ checked: !startsOn });
  }

  await dialog.getByRole("button", { name: /^Next$/i }).click();
  const save = dialog.getByRole("button", { name: /Save New Camera/i });
  await expect(save).toBeEnabled({ timeout: 15_000 });
  await save.click();

  // the camera PUT is the one carrying update_topic; go2rtc follows without it
  await expect
    .poll(() => saved.some((body) => "update_topic" in body), {
      timeout: 15_000,
    })
    .toBe(true);

  const cameraSave = saved.find((body) => "update_topic" in body) as {
    update_topic: string;
    config_data: {
      cameras: Record<string, { ffmpeg: { apple_compatibility?: boolean } }>;
    };
  };
  expect(cameraSave.update_topic).toBe("config/cameras/hevc_test_camera/add");
  return cameraSave.config_data.cameras.hevc_test_camera.ffmpeg;
}
