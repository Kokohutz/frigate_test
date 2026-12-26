/**
 * Playwright config for the scripts in e2e/docs-media, which make the pictures and the demo
 * for README.md. They aren't tests, so they live outside e2e/specs and are exempt from the
 * lint rules for specs. They need ffmpeg, and "npm run build" first.
 *
 *   README_SHOTS=1 npx playwright test readme-screenshots --config e2e/playwright.docs.config.ts
 *   README_DEMO=1 npx playwright test readme-demo --config e2e/playwright.docs.config.ts --project=desktop
 */

import { defineConfig, devices } from "@playwright/test";
import { resolve, dirname } from "node:path";
import { fileURLToPath } from "node:url";

const __dirname = dirname(fileURLToPath(import.meta.url));
const webRoot = resolve(__dirname, "..");

const DESKTOP_UA =
  "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36";
const MOBILE_UA =
  "Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.0 Mobile/15E148 Safari/604.1";

export default defineConfig({
  testDir: "./docs-media",
  workers: 2,
  reporter: [["line"]],
  timeout: 60_000,

  use: {
    baseURL: "http://localhost:4173",
  },

  webServer: {
    command: "npx vite preview --port 4173",
    port: 4173,
    cwd: webRoot,
    reuseExistingServer: true,
  },

  projects: [
    {
      name: "desktop",
      use: {
        ...devices["Desktop Chrome"],
        // large letters, as the pictures are shown much smaller in the README
        viewport: { width: 1440, height: 810 },
        deviceScaleFactor: 4 / 3,
        userAgent: DESKTOP_UA,
      },
    },
    {
      name: "mobile",
      use: {
        ...devices["Desktop Chrome"],
        viewport: { width: 390, height: 844 },
        deviceScaleFactor: 2,
        userAgent: MOBILE_UA,
        isMobile: true,
        hasTouch: true,
      },
    },
  ],
});
