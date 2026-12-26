/**
 * README demo GIF frame generator — not a test suite.
 *
 * Drives a short product tour (Local/Offline Mode toggle → model converter)
 * and dumps numbered PNG frames into /tmp/demo-frames. A Pillow script assembles them into
 * docs/images/demo.gif afterwards.
 *
 * Run explicitly (skipped unless README_GIF=1):
 *
 *   README_GIF=1 npx playwright test readme-demo-gif --config e2e/playwright.docs.config.ts --project=desktop
 */

import { test } from "../fixtures/frigate-test";
import { mkdirSync, rmSync } from "node:fs";

const FRAME_DIR = "/tmp/demo-frames";

test.skip(() => process.env.README_GIF !== "1", "README_GIF not set");

test.describe("README demo gif @screenshots", () => {
  test("capture tour frames", async ({ frigateApp }) => {
    test.skip(frigateApp.isMobile, "desktop only");
    test.setTimeout(180_000);

    rmSync(FRAME_DIR, { recursive: true, force: true });
    mkdirSync(FRAME_DIR, { recursive: true });

    const page = frigateApp.page;
    // 16:9 1080p — assemble_gif.py emits the GIF at the same resolution
    await page.setViewportSize({ width: 1920, height: 1080 });
    await page.addInitScript(() => {
      localStorage.setItem(
        "frigate-ui-theme",
        JSON.stringify({ theme: "dark" }),
      );
    });

    let frame = 0;
    const snap = async (copies = 1) => {
      const buf = await page.screenshot();
      const { writeFileSync } = await import("node:fs");
      for (let i = 0; i < copies; i++) {
        writeFileSync(
          `${FRAME_DIR}/${String(frame).padStart(4, "0")}.png`,
          buf,
        );
        frame++;
      }
    };

    // ---- Scene 1: Local / Offline Mode -----------------------------
    await page.goto("/settings?page=localMode");
    await page.waitForTimeout(2500);
    await snap(12);
    // flip the toggle — the mocked PUT returns success and SWR refetches
    // the same (unchanged) config, so re-render keeps OFF; still shows
    // the interaction + toast.
    await page.locator("#local-mode-toggle").click();
    await page.waitForTimeout(700);
    await snap(18);

    // ---- Scene 2: model converter ----------------------------------
    await page.goto("/settings?page=modelConverter");
    await page.waitForTimeout(2500);
    await snap(16);

    // eslint-disable-next-line no-console
    console.log(`captured ${frame} frames in ${FRAME_DIR}`);
  });
});
