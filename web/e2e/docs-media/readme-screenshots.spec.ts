/**
 * Takes the pictures for README.md, in both themes, on a computer and on a phone.
 * This isn't a test, so it's skipped unless it's asked for. It needs ffmpeg.
 *
 *   npm run build
 *   README_SHOTS=1 npx playwright test readme-screenshots --config e2e/playwright.docs.config.ts
 *
 * What the cameras show is drawn by home.ts. There are no real people in it.
 */
import { mkdirSync, writeFileSync } from "node:fs";
import { dirname, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { AUTOMATIC_CLIPS } from "../../src/types/export";
import { expect, type FrigateApp, test } from "../fixtures/frigate-test";
import { NOW } from "./day";
import { Studio } from "./film";
import { GATE, nowWith, PATHS, tellAbout, visit, watch } from "./visit";

test.skip(() => process.env.README_SHOTS !== "1", "README_SHOTS not set");

const FOLDER =
  process.env.README_FOLDER ??
  resolve(
    dirname(fileURLToPath(import.meta.url)),
    "../../../docs/images/readme",
  );

type Scene = {
  /** Where it's taken, or on both. */
  on?: "desktop" | "phone";
  /** How high the window is, unless it's as usual. */
  height?: number;
  take: (app: FrigateApp, studio: Studio) => Promise<unknown>;
};

const SCENES: Record<string, Scene> = {
  live: {
    on: "desktop",
    take: (app, studio) => watch(app, "/#front_door", "courier", studio),
  },
  "auto-view": {
    on: "phone",
    take: (app, studio) =>
      watch(app, "/auto-view", "courier", studio, () =>
        expect(app.page.getByTestId("auto-view")).toContainText("All quiet"),
      ),
  },
  line: { take: (app) => visit(app, `${PATHS}&line=${GATE.flat().join("_")}`) },
  unusual: { on: "desktop", take: (app) => visit(app, "/review") },
  messages: { take: (app) => visit(app, "/settings?page=messages") },
  pipeline: {
    height: 900,
    take: async (app) => {
      await visit(app, "/pipeline", { now: () => nowWith("courier") });
      await expect(app.page.getByText("Nothing moves").first()).toBeVisible();
      tellAbout(app, { courier: NOW - 5 });
    },
  },
  "tune-up": { on: "desktop", take: (app) => visit(app, "/system#tuneUp") },
  "second-disk": {
    on: "desktop",
    take: (app) => visit(app, "/settings?page=globalSecondDisk"),
  },
  clips: {
    on: "desktop",
    take: (app) =>
      visit(app, `/export?caseId=${AUTOMATIC_CLIPS}`, {
        settings: {
          assistants: { enabled: true, auto_clips: { enabled: true } },
        },
      }),
  },
  "local-mode": {
    on: "desktop",
    take: (app) =>
      visit(app, "/settings?page=localMode", {
        settings: { local_mode: true },
      }),
  },
  accounts: {
    on: "desktop",
    take: async (app) => {
      await visit(app, "/settings?page=integrationGenerativeAi");
      await app.page.getByText("Router", { exact: true }).click();
      await app.page.getByText("Sam · gemini").scrollIntoViewIfNeeded();
    },
  },
};

/** Save what's on the screen. */
async function save(app: FrigateApp, name: string, theme: string) {
  const { page } = app;
  const shot = await page.screenshot({ animations: "disabled" });
  // WebP is a fraction of the size, and the browser knows how to write it
  const picture = await page.evaluate(
    async (url) => {
      const image = new Image();
      image.src = url;
      await image.decode();
      const canvas = document.createElement("canvas");
      [canvas.width, canvas.height] = [image.width, image.height];
      canvas.getContext("2d")!.drawImage(image, 0, 0);
      return canvas.toDataURL("image/webp", 0.9).split(",")[1];
    },
    `data:image/png;base64,${shot.toString("base64")}`,
  );
  mkdirSync(FOLDER, { recursive: true });
  writeFileSync(
    `${FOLDER}/${app.isMobile ? "phone-" : ""}${name}-${theme}.webp`,
    Buffer.from(picture, "base64"),
  );
}

for (const theme of ["dark", "light"]) {
  for (const [name, { on, height, take }] of Object.entries(SCENES)) {
    test(`${name} ${theme}`, async ({ frigateApp, browser }) => {
      const { page, isMobile } = frigateApp;
      test.skip(
        on !== undefined && (on === "phone") !== isMobile,
        `on a ${on}`,
      );

      if (height && !isMobile) {
        await page.setViewportSize({ ...page.viewportSize()!, height });
      }

      await page.addInitScript((theme) => {
        localStorage.setItem("frigate-ui-theme", JSON.stringify({ theme }));
      }, theme);
      const studio = await Studio.open(browser);
      await take(frigateApp, studio);
      await studio.close();
      await expect(page.locator("#pageRoot")).toBeVisible();
      // pictures appear, and lines are drawn
      await page.waitForTimeout(2500);
      await save(frigateApp, name, theme);
    });
  }
}
