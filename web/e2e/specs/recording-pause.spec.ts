/**
 * Whoever stops a recording wants to look at that picture, whatever happens behind it:
 * another quality, for example, is another video, which has to load first.
 */
import type { Page } from "@playwright/test";
import { test, expect, type FrigateApp } from "../fixtures/frigate-test";
import { openRecording, type RecordedWalk, START } from "../helpers/recording";
import { openDetails } from "../helpers/recording-details";

/** How long after a video has loaded something may still come. */
const WAIT = 2500;

function buttonOf({ page }: FrigateApp, name: string) {
  return page.getByRole("button", { name, exact: true });
}

async function chooseQuality(app: FrigateApp, quality: "Original" | "Low") {
  const { page, isMobile } = app;

  if (isMobile) {
    await buttonOf(app, "Filters").click();
    await buttonOf(app, "Quality").click();
    await page.getByText(quality, { exact: true }).click();
    await expect(page.getByRole("dialog")).toHaveCount(0);
  } else {
    await buttonOf(app, "Quality").click();
    await page
      .getByRole("menuitemradio", { name: new RegExp(`^${quality}`) })
      .click();
  }
}

/** Such a video only loads once the returned function is called. */
async function holdBack(page: Page, address: string) {
  let release = () => {};
  const isReleased = new Promise<void>((resolve) => (release = resolve));
  await page.route(address, async (route) => {
    await isReleased;
    await route.fallback();
  });
  return release;
}

/** Whether there's a picture of the video that was chosen last. */
function hasPicture({ page }: FrigateApp) {
  return page
    .locator("video")
    .evaluate((video: HTMLVideoElement) => video.readyState >= 2);
}

/** The video is there, and stays at this second of the clip. */
async function expectStopped(
  app: FrigateApp,
  walk: RecordedWalk,
  second: number,
) {
  const { page } = app;
  await expect.poll(() => hasPicture(app)).toBe(true);
  await page.evaluate(
    (time) => new Promise((resolve) => setTimeout(resolve, time)),
    WAIT,
  );
  expect(await walk.isPaused()).toBe(true);
  expect(Math.abs((await walk.second()) - second)).toBeLessThan(0.1);
  await expect(page.locator("video")).toBeVisible();
  await expect(page.getByLabel("Loading…")).toHaveCount(0);
}

/** A single click is enough for that. */
async function expectToGoOn(app: FrigateApp, walk: RecordedWalk) {
  const second = await walk.second();

  if (!app.isMobile) {
    // phones keep the buttons there while it's stopped
    await walk.showControls();
  }

  await buttonOf(app, "Play").click();
  await expect.poll(() => walk.second()).toBeGreaterThan(second + 0.5);
  await expect(buttonOf(app, "Pause")).toBeVisible();
}

test.describe("A recording that somebody has stopped @high @mobile", () => {
  test("stays there in another quality", async ({ frigateApp }) => {
    const { page } = frigateApp;
    const walk = await openRecording(frigateApp);
    await walk.showControls();
    await buttonOf(frigateApp, "Pause").click();
    await expect.poll(() => walk.isPaused()).toBe(true);
    const second = await walk.second();

    const playlist = page.waitForRequest(/\/vod\/front_door\/main\//);
    await chooseQuality(frigateApp, "Original");
    await playlist;
    await expectStopped(frigateApp, walk, second);
    await expectToGoOn(frigateApp, walk);
  });

  test("stays there if the next video was loading already", async ({
    frigateApp,
  }) => {
    const walk = await openRecording(frigateApp);
    await walk.showControls();
    const load = await holdBack(frigateApp.page, "**/vod/front_door/sub/**");
    await chooseQuality(frigateApp, "Low");
    await expect.poll(() => hasPicture(frigateApp)).toBe(false);
    await buttonOf(frigateApp, "Pause").click();
    await expect(buttonOf(frigateApp, "Play")).toBeVisible();

    load();
    await expect.poll(() => hasPicture(frigateApp)).toBe(true);
    await expectStopped(frigateApp, walk, await walk.second());
    await expectToGoOn(frigateApp, walk);
  });
});

/** Somebody walks, and stands still from second 25 on. It's stopped before that. */
async function openStopped(app: FrigateApp): Promise<RecordedWalk> {
  const walk = await openDetails(app, {
    timeline: [
      { second: 2, class_type: "visible", box: [0.1, 0.5, 0.1, 0.4] },
      { second: 25, class_type: "stationary", box: [0.6, 0.5, 0.1, 0.4] },
    ],
  });
  await expect.poll(() => walk.second()).toBeGreaterThan(0.5);
  await walk.showControls();
  await buttonOf(app, "Pause").click();
  await expect.poll(() => walk.isPaused()).toBe(true);
  return walk;
}

/** Shows how they stand there, which is far enough away to need another video. */
async function showStanding({ page }: FrigateApp) {
  const playlist = page.waitForRequest((request) =>
    request.url().includes(`/start/${START + 20}/`),
  );
  await page.getByText("Person became stationary").click();
  await playlist;
}

/** The one around whoever was chosen, which is only there while it's stopped. */
function frameIn({ page }: FrigateApp) {
  return page.locator("svg rect[opacity]");
}

/** From now on, the video tells its time all the time, and the page is slow. */
async function slowDown({ page }: FrigateApp) {
  await page.locator("video").evaluate((video: HTMLVideoElement) => {
    const { port1, port2 } = new MessageChannel();
    port1.onmessage = () => {
      video.dispatchEvent(new Event("timeupdate"));
      port2.postMessage(null);
    };
    port2.postMessage(null);
    setTimeout(() => port1.close(), 3000);
  });
  const session = await page.context().newCDPSession(page);
  await session.send("Emulation.setCPUThrottlingRate", { rate: 4 });
}

test.describe("The details beside a recording @high @mobile", () => {
  test("show a moment for as long as somebody wants", async ({
    frigateApp,
  }) => {
    const { page } = frigateApp;
    const walk = await openStopped(frigateApp);
    await showStanding(frigateApp);
    await expectStopped(frigateApp, walk, 25);
    const frame = frameIn(frigateApp);
    await expect(frame).toBeVisible();
    await expectToGoOn(frigateApp, walk);
    await expect(frame).toHaveCount(0);

    // and while it plays, it goes on with another moment
    await page.getByText("Person detected").click();
    await expect.poll(() => walk.second()).toBeLessThan(10);
    const second = await walk.second();
    await expect.poll(() => walk.second()).toBeGreaterThan(second + 1);
  });

  test("keep their person if the video from before still tells its time", async ({
    frigateApp,
  }) => {
    const walk = await openStopped(frigateApp);
    await slowDown(frigateApp);
    await showStanding(frigateApp);
    await expectStopped(frigateApp, walk, 25);
    await expect(frameIn(frigateApp)).toBeVisible();
  });
});
