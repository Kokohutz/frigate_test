/**
 * Smooth motion: a canvas with more pictures per second lies on the video.
 *
 * A stand-in for the worker paints everything green, since the machines that run the
 * tests have no GPU. Whether the real one draws the right pictures is checked when the
 * image is built, see docker/main/build_motion_model.py.
 */
import { test, expect, type FrigateApp } from "../fixtures/frigate-test";
import { openPlayingAutoView } from "../helpers/auto-view";
import { openRecording } from "../helpers/recording";
import { installSmoothVideo } from "../helpers/smooth-video";

const START = "Smooth motion with up to 60 pictures per second";
const RUNNING = "Smooth motion: 60 pictures per second instead of 10";
const COMPUTED = "Your device calculates the pictures between";
const NO_GPU = "let pages calculate on the GPU";
const TOO_SLOW = "This device is too slow for this video";

const SLOW_WORKER = `
  self.onmessage = ({ data }) =>
    data.type === "start" &&
    self.postMessage({ type: "failed", failure: "too-slow", message: "90 ms" });
`;

type Setup = {
  settings?: { enabled: boolean; by_default: boolean };
  worker?: string;
  hasGpu?: boolean;
};

async function open(
  app: FrigateApp,
  {
    settings = { enabled: true, by_default: false },
    worker,
    hasGpu = true,
  }: Setup = {},
) {
  const { page } = app;

  if (!hasGpu) {
    await page.addInitScript(() => {
      // drawing in a worker needs both
      delete (window as { OffscreenCanvas?: unknown }).OffscreenCanvas;
    });
  }

  const walk = await openRecording(app, {
    settings: { smooth_video: settings },
    mock: (page) => installSmoothVideo(page, worker),
  });
  await walk.showControls();
  return {
    walk,
    canvas: page.getByTestId("smooth-video"),
    button: page.getByRole("button", { name: /smooth motion|too slow/i }),
  };
}

test.describe("Smooth motion @high @mobile", () => {
  test("covers the video exactly while it plays, and only then", async ({
    frigateApp,
  }) => {
    const { page } = frigateApp;
    const { walk, canvas, button } = await open(frigateApp);
    await expect(button).toHaveAccessibleName(START);
    await expect(canvas).toHaveCount(0);

    await button.click();
    await expect(page.getByText(COMPUTED)).toBeVisible();
    await expect(canvas).toBeVisible();
    await expect(button).toHaveAccessibleName(RUNNING);
    await expect(button).toHaveAttribute("aria-pressed", "true");

    const picture = await canvas.boundingBox();
    const video = await page.locator("video").first().boundingBox();
    expect(picture!.width).toBeLessThanOrEqual(video!.width + 1);
    expect(picture!.x).toBeGreaterThanOrEqual(video!.x - 1);
    expect(picture!.y).toBeGreaterThanOrEqual(video!.y - 1);

    // a paused video shows what the camera saw
    await page.keyboard.press("Space");
    await expect.poll(() => walk.isPaused()).toBe(true);
    await expect(canvas).toBeHidden();

    await page.keyboard.press("Space");
    await expect(canvas).toBeVisible();

    await button.click();
    await expect(canvas).toHaveCount(0);
    await expect(button).toHaveAccessibleName(START);
  });

  test("is remembered by the device", async ({ frigateApp }) => {
    const { page } = frigateApp;
    const { canvas, button } = await open(frigateApp);
    await button.click();
    await expect(canvas).toBeVisible();
    await page.reload();
    await expect(canvas).toBeVisible();
  });

  test("says so if the device is too slow, and leaves the video alone", async ({
    frigateApp,
  }) => {
    const { page } = frigateApp;
    const { canvas, button } = await open(frigateApp, { worker: SLOW_WORKER });
    await button.click();
    await expect(page.getByText(TOO_SLOW)).toBeVisible();
    await expect(canvas).toBeHidden();
    await expect(button).toHaveAttribute("aria-pressed", "false");
  });

  test("can't be turned on without a GPU", async ({ frigateApp }) => {
    const { page } = frigateApp;
    const { canvas, button } = await open(frigateApp, { hasGpu: false });
    await button.click();
    await expect(page.getByText(NO_GPU)).toBeVisible();
    await expect(canvas).toHaveCount(0);
  });

  test("can be on from the start", async ({ frigateApp }) => {
    const { canvas } = await open(frigateApp, {
      settings: { enabled: true, by_default: true },
    });
    await expect(canvas).toBeVisible();
  });

  test("isn't offered if it's off for everybody", async ({ frigateApp }) => {
    const { button } = await open(frigateApp, {
      settings: { enabled: false, by_default: true },
    });
    await expect(button).toHaveCount(0);
  });
});

test.describe("Smooth motion in the auto view @high @mobile", () => {
  test("is for a camera that's alone in front", async ({ frigateApp }) => {
    const { page } = frigateApp;
    const cameras = ["front_door", "backyard"];
    const view = await openPlayingAutoView(frigateApp, cameras, {
      config: { smooth_video: { enabled: true, by_default: true } },
      mock: () => installSmoothVideo(page),
    });
    const smooth = page.getByTestId("smooth-video");

    view.see("1", "front_door");
    await expect(view.front).toHaveCount(1);
    await expect(smooth).toBeVisible();

    // two at once would be too much for many devices
    view.see("2", "backyard");
    await expect(view.front).toHaveCount(2);
    await expect(smooth).toHaveCount(0);

    view.lose("1", "front_door");
    await view.waitFor(() => view.front.count(), 1);
    await expect(
      view.camera("Backyard").getByTestId("smooth-video"),
    ).toBeVisible();
    await expect(smooth).toHaveCount(1);
  });
});
