/**
 * Add-camera wizard - how the video of a Reolink camera gets to go2rtc.
 *
 * The server tries HTTP first, and RTSP after that. A stream over HTTP is registered with
 * go2rtc through ffmpeg, and one over RTSP is no reason for a warning, as the other way
 * has been tried.
 */

import { test, expect, type FrigateApp } from "../../fixtures/frigate-test";
import {
  goToStreams,
  HOST,
  MAIN,
  mockStreamSearch,
  startWizard,
} from "../../helpers/stream-search";

const OVER_HTTP = `http://${HOST}/flv?port=1935&app=bcs&stream=channel0_main.bcs&user=admin&password=pw`;
const OVER_RTSP = `rtsp://admin:pw@${HOST}:554/Preview_01_main`;

/** Drive the wizard to its last step, and note what go2rtc is told. */
async function goToEnd(app: FrigateApp, url: string) {
  const { page } = app;
  const told: string[] = [];
  // not in the default mock; unmocked it 500s and trips the error collector
  await page.route("**/api/config/raw_paths", (route) =>
    route.fulfill({ json: {} }),
  );
  await page.route("**/api/go2rtc/streams/**", (route) => {
    const src = new URL(route.request().url()).searchParams.get("src");
    if (src) told.push(src);
    return route.fulfill({ json: {} });
  });
  await mockStreamSearch(page, {
    make: "reolink",
    streams: [{ ...MAIN, url }],
  });
  await app.goto("/settings?page=cameraManagement");
  const dialog = await startWizard(page);
  await goToStreams(dialog);
  await dialog.getByRole("button", { name: /^Next$/i }).click();
  await expect(
    dialog.getByRole("button", { name: /Save New Camera/i }),
  ).toBeVisible();
  return { dialog, told };
}

test.describe("Camera wizard Reolink streams @medium @mobile", () => {
  test("over HTTP go through ffmpeg", async ({ frigateApp }) => {
    const { dialog, told } = await goToEnd(frigateApp, OVER_HTTP);
    await expect.poll(() => told[0]).toMatch(/^ffmpeg:http:\/\//);
    await expect(
      dialog.getByText("Reolink HTTP streams should use FFmpeg"),
    ).toHaveCount(0);
  });

  test("over RTSP come without a warning", async ({ frigateApp }) => {
    const { dialog } = await goToEnd(frigateApp, OVER_RTSP);
    await expect(
      dialog.getByText("Reolink RTSP is not recommended"),
    ).toHaveCount(0);
  });
});
