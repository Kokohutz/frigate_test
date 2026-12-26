/**
 * README screenshot generator — not a test suite.
 *
 * Captures the docs/images/v2 screenshots referenced from README.md.
 * All desktop shots are 16:9 1080p (1920×1080, set by the desktop project
 * in playwright.docs.config.ts). Run explicitly (skipped unless README_SHOTS=1):
 *
 *   README_SHOTS=1 npx playwright test readme-screenshots --config e2e/playwright.docs.config.ts
 */

import { test } from "../fixtures/frigate-test";
import { mkdirSync } from "node:fs";
import { resolve, dirname } from "node:path";
import { fileURLToPath } from "node:url";
import type { Page } from "@playwright/test";

const __dirname = dirname(fileURLToPath(import.meta.url));
const OUT_DIR = resolve(__dirname, "../../../docs/images/v2");
mkdirSync(OUT_DIR, { recursive: true });

const THEMES = ["dark", "light"] as const;

test.skip(() => process.env.README_SHOTS !== "1", "README_SHOTS not set");

async function setTheme(page: Page, theme: string) {
  await page.addInitScript((t) => {
    localStorage.setItem("frigate-ui-theme", JSON.stringify({ theme: t }));
  }, theme);
}

const MOCK_USERS = [
  { username: "admin", role: "admin", totp_enabled: true },
  { username: "alice", role: "admin", totp_enabled: false },
  { username: "kid", role: "gate", totp_enabled: false },
  { username: "viewer1", role: "viewer", totp_enabled: false },
];

async function installUsers(page: Page) {
  await page.route("**/api/users", (route) => {
    if (route.request().method() === "GET") {
      return route.fulfill({ json: MOCK_USERS });
    }
    return route.fulfill({ json: { success: true } });
  });
}

async function installTotpEndpoints(page: Page) {
  await page.route("**/api/2fa/setup", (route) =>
    route.fulfill({
      json: {
        secret: "JBSWY3DPEHPK3PXPMNQGSZTBOI4WIYY=",
        uri: "otpauth://totp/Argus:alice?secret=JBSWY3DPEHPK3PXPMNQGSZTBOI4WIYY=&issuer=Argus",
      },
    }),
  );
  await page.route("**/api/2fa/enable", (route) =>
    route.fulfill({
      json: {
        recovery_codes: [
          "K7QP-2MXR-9TLD",
          "H3VN-8WCY-4JSB",
          "R9FK-5ZQM-1XPT",
          "D2LW-7HNG-6YVC",
          "T8BJ-3RKS-0QMF",
          "W5XD-9PLH-2NZR",
          "M1CV-6TQY-8KJW",
          "F4SN-0GXB-5RHL",
        ],
      },
    }),
  );
}

test.describe("README screenshots @screenshots", () => {
  for (const theme of THEMES) {
    // ---- Local / Offline Mode ------------------------------------------
    test(`local mode view ${theme}`, async ({ frigateApp }) => {
      test.skip(frigateApp.isMobile, "desktop only");
      await setTheme(frigateApp.page, theme);
      await frigateApp.api.install({
        config: { local_mode: true } as never,
      });
      await frigateApp.goto("/settings?page=localMode");
      await frigateApp.page.waitForTimeout(2500);
      await frigateApp.page.screenshot({
        path: `${OUT_DIR}/localmode-on-${theme}.png`,
      });
    });

    // ---- Model converter --------------------------------------------------
    test(`model converter ${theme}`, async ({ frigateApp }) => {
      test.skip(frigateApp.isMobile, "desktop only");
      const page = frigateApp.page;
      await setTheme(page, theme);
      await page.route("**/api/models/targets", (route) =>
        route.fulfill({
          json: {
            targets: [
              "onnx",
              "tflite",
              "tflite_edgetpu",
              "tensorrt",
              "openvino",
              "rknn",
              "hailo",
            ],
            sources: ["pt", "pth", "onnx", "tflite", "h5", "pb", "engine"],
            detector_suggestions: {
              coral_tpu: "tflite_edgetpu",
              nvidia_gpu: "tensorrt",
              intel_igpu: "openvino",
            },
          },
        }),
      );
      await frigateApp.goto("/settings?page=modelConverter");
      await page.waitForTimeout(2500);
      await page.screenshot({
        path: `${OUT_DIR}/model-converter-${theme}.png`,
      });

      // Open the target-format dropdown for the second shot
      await page.getByRole("combobox").click();
      await page.waitForTimeout(500);
      await page.screenshot({
        path: `${OUT_DIR}/model-converter-targets-${theme}.png`,
      });
    });

    // ---- Users list ---------------------------------------------------------
    test(`users list ${theme}`, async ({ frigateApp }) => {
      test.skip(frigateApp.isMobile, "desktop only");
      await setTheme(frigateApp.page, theme);
      await installUsers(frigateApp.page);
      await frigateApp.goto("/settings?page=users");
      await frigateApp.page.waitForTimeout(2500);
      await frigateApp.page.screenshot({
        path: `${OUT_DIR}/users-list-${theme}.png`,
      });
    });

    // ---- 2FA enrollment wizard (all four stages) -------------------------
    test(`2fa wizard ${theme}`, async ({ frigateApp }) => {
      test.skip(frigateApp.isMobile, "desktop only");
      const page = frigateApp.page;
      await setTheme(page, theme);
      await installUsers(page);
      await installTotpEndpoints(page);
      await frigateApp.goto("/settings?page=users");
      await page.waitForTimeout(2500);

      // alice is the admin without 2FA — her row has the Enable button
      await page.getByRole("button", { name: "Enable 2FA" }).click();
      await page.waitForTimeout(600);
      await page.screenshot({ path: `${OUT_DIR}/twofa-intro-${theme}.png` });

      await page.getByRole("button", { name: "Continue" }).click();
      await page.waitForTimeout(600);
      await page.screenshot({ path: `${OUT_DIR}/twofa-scan-${theme}.png` });

      await page.getByRole("button", { name: "I've scanned it" }).click();
      await page.waitForTimeout(400);
      await page.locator('input[placeholder="000000"]').fill("123456");
      await page.waitForTimeout(300);
      await page.screenshot({ path: `${OUT_DIR}/twofa-verify-${theme}.png` });

      await page.getByRole("button", { name: "Verify", exact: true }).click();
      await page.waitForTimeout(600);
      await page.screenshot({
        path: `${OUT_DIR}/twofa-recovery-${theme}.png`,
      });
    });

    // ---- Mobile settings menu ----------------------------------------------
    test(`mobile settings menu ${theme}`, async ({ frigateApp }) => {
      test.skip(!frigateApp.isMobile, "mobile only");
      await setTheme(frigateApp.page, theme);
      await frigateApp.api.install({
        config: { local_mode: true } as never,
      });
      await frigateApp.goto("/settings");
      await frigateApp.page.waitForTimeout(2500);
      await frigateApp.page.screenshot({
        path: `${OUT_DIR}/mobile-settings-menu-${theme}.png`,
      });
    });
  }
});
