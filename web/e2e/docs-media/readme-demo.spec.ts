/**
 * Films the demo for README.md: docs/images/readme/demo.webp
 * This isn't a test, so it's skipped unless it's asked for. It needs ffmpeg.
 *
 *   npm run build
 *   README_DEMO=1 npx playwright test readme-demo --config e2e/playwright.docs.config.ts --project=desktop
 */
import { mkdirSync } from "node:fs";
import { dirname, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import type { Browser } from "@playwright/test";
import { expect, FrigateApp, test } from "../fixtures/frigate-test";
import { PathsPage } from "../helpers/paths";
import { type MomentName, MOMENTS, NOW, pictureOf, quietNow } from "./day";
import type { Box } from "./draw";
import { type Scene, Studio } from "./film";
import type { CameraName } from "./home";
import { glide, Pointer, RATE, Recorder } from "./recorder";
import { GATE, installHome, LiveVideo, PATHS, tellAbout } from "./visit";

test.skip(() => process.env.README_DEMO !== "1", "README_DEMO not set");

const FILE =
  process.env.README_DEMO_FILE ??
  resolve(
    dirname(fileURLToPath(import.meta.url)),
    "../../../docs/images/readme/demo.webp",
  );

const SIZE = { width: 1200, height: 675 };

/** When the page's clock stops, which has to be after everything is loaded. */
const START = NOW + 20;

/** Finds what it's told, in the picture of each camera. */
const DETECTOR = `
  self.found = {};
  const canvas = new OffscreenCanvas(1, 1);
  const context = canvas.getContext("2d", { willReadFrequently: true });

  /** Only the patio in the backyard is red. */
  function cameraOf(picture) {
    const [x, y] = [picture.width * 0.5, picture.height * 0.95];
    context.drawImage(picture, x, y, 1, 1, 0, 0, 1, 1);
    const [red, , blue] = context.getImageData(0, 0, 1, 1).data;
    return red - blue > 45 ? "backyard" : "front_door";
  }

  self.onmessage = ({ data: { type, id, picture, area = [0, 0, 1, 1] } }) => {
    if (type === "load") {
      const device = { kind: "gpu", vendor: "apple", half: true };
      self.postMessage({ type: "loaded", device });
      return;
    }

    const size = [area[2] - area[0], area[3] - area[1]];
    const detections = (self.found[cameraOf(picture)] ?? []).map((box) => ({
      label: "person",
      score: 0.92,
      box: box.map((place, i) => (place - area[i % 2]) / size[i % 2]),
    }));
    self.postMessage({ type: "detected", id, detections, runTime: 8 });
  };
`;

/** Open a page and stop its clock as soon as it's ready. */
async function open(
  browser: Browser,
  path: string,
  isReady: (app: FrigateApp) => Promise<unknown>,
  setup: Parameters<typeof installHome>[1] = {},
) {
  const context = await browser.newContext({ viewport: SIZE });
  const page = await context.newPage();
  const app = new FrigateApp(page, "desktop");
  await page.clock.install({ time: NOW * 1000 });
  await page.addInitScript(() => {
    localStorage.setItem("frigate-ui-theme", JSON.stringify({ theme: "dark" }));
  });
  await installHome(app, { detector: DETECTOR, ...setup });
  await app.goto(path);
  await isReady(app);
  await page.clock.pauseAt(START * 1000);
  return { app, page, recorder: new Recorder(page) };
}

/** A courier brings a parcel, and then Alex plays with the dog in the garden. */
async function filmAutoView(
  browser: Browser,
  studio: Studio,
): Promise<Scene[]> {
  const video = new LiveVideo();
  const quiet = quietNow();
  let now = quiet;
  const { app, page, recorder } = await open(
    browser,
    "/auto-view",
    ({ page }) =>
      expect(page.getByTestId("auto-view")).toContainText("All quiet"),
    { video, now: () => now },
  );
  /** From when on each of them is there, and how far they are by then. */
  const play: [MomentName, number, number][] = [
    ["courier", 1, -5.4],
    ["garden", 4.5, -4.6],
  ];

  recorder.direct = async (second) => {
    const found: Partial<Record<CameraName, Box[]>> = {};
    now = { ...quiet };

    for (const [name, from, start] of play) {
      const { camera } = MOMENTS[name];

      if (second >= from) {
        const { shot, box } = pictureOf(name, second - from + start);
        now[camera] = String(shot);
        found[camera] = [box];
      }

      if (video.isWatched(camera)) {
        const picture = await studio.live(now[camera]);
        // the player only shows one when the next one has started
        video.send(camera, picture);
        video.send(camera, picture);
      }
    }

    const [worker] = page.workers();
    await worker?.evaluate((found) => Object.assign(self, { found }), found);

    // the server needs a moment to be sure
    const seen = play.filter(([, from]) => second >= from + 0.5);

    if (seen.some(([, from]) => second === from + 0.5)) {
      tellAbout(
        app,
        Object.fromEntries(seen.map(([name, from]) => [name, START + from])),
      );
    }
  };
  await recorder.roll(9);
  const caption = "The auto view brings what happens to the front";
  return [{ caption, pictures: recorder.pictures }];
}

/** Somebody asks who came through the gate, and wants to know it the next time. */
async function filmPaths(browser: Browser): Promise<Scene[]> {
  const { app, page, recorder } = await open(browser, PATHS, ({ page }) =>
    expect(page.getByText("43 objects")).toBeVisible(),
  );
  const paths = new PathsPage(app, [], undefined);
  const pointer = new Pointer(page, recorder, [640, 420]);
  await recorder.roll(1.2);
  await pointer.click(page.getByRole("radio", { name: "Line" }), 0.8);
  await recorder.roll(0.6);
  const picture = (await paths.picture.boundingBox())!;

  for (const [i, [x, y]] of GATE.entries()) {
    await pointer.drag(
      paths.handle(`Move end ${i + 1} of the line`),
      [picture.x + x * picture.width, picture.y + y * picture.height],
      0.7,
    );
  }

  await recorder.roll(1);
  const question = recorder.pictures.splice(0);
  await pointer.click(
    page.getByRole("button", { name: "Tell me next time" }),
    0.9,
  );
  await recorder.roll(1.2);
  await pointer.click(page.getByRole("button", { name: "Save" }), 0.8);
  await recorder.roll(1.5);
  return [
    { caption: "Draw a line and see who crossed it today", pictures: question },
    { caption: "Get a message the next time", pictures: recorder.pictures },
  ];
}

/** Along the way that everything takes, from the top to the bottom. */
async function filmPipeline(browser: Browser): Promise<Scene[]> {
  const { shot } = pictureOf("courier");
  const now = { ...quietNow(), front_door: String(shot) };
  const { app, page, recorder } = await open(
    browser,
    "/pipeline",
    ({ page }) => expect(page.getByText("Nothing moves").first()).toBeVisible(),
    { now: () => now },
  );
  tellAbout(app, { courier: START - 5 });
  await recorder.roll(0.5);
  recorder.pictures.length = 0;
  const [from, to] = [0.8, 4.2];
  const heading = page.getByRole("heading", { name: "Pipeline" });
  const view = page.locator(".scrollbar-container", { has: heading });
  recorder.direct = (second) =>
    view.evaluate(
      (view, share) => {
        view.scrollTop = share * (view.scrollHeight - view.clientHeight);
      },
      glide((second - from) / (to - from)),
    );
  await recorder.roll(to + 1.3);
  const caption = "Follow it all the way, from the cameras to your phone";
  return [{ caption, pictures: recorder.pictures }];
}

test("demo", async ({ browser }, { project }) => {
  test.skip(project.name !== "desktop", "on a computer");
  test.setTimeout(900_000);
  const studio = await Studio.open(browser);
  const scenes: Scene[] = [];

  for (const film of [filmAutoView, filmPaths, filmPipeline]) {
    scenes.push(...(await film(browser, studio)));
  }

  mkdirSync(dirname(FILE), { recursive: true });
  await studio.show(scenes, RATE, FILE);
  await studio.close();
});
