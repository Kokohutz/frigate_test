/**
 * Resting cameras -- MEDIUM tier.
 *
 * Cameras decode only a part of their video while nothing moves. Below the
 * switch for that, the settings tell how much a camera rests, or what keeps it
 * from resting and what to do about it.
 */

import { readFileSync } from "node:fs";
import { dirname, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { test, expect, type FrigateApp } from "../../fixtures/frigate-test";
import { statsFactory } from "../../fixtures/mock-data/stats";
import type { RestObstacle, RestStats } from "../../../src/types/stats";

const __dirname = dirname(fileURLToPath(import.meta.url));
const CONFIG_SCHEMA = JSON.parse(
  readFileSync(
    resolve(__dirname, "../../fixtures/mock-data/config-schema.json"),
    "utf-8",
  ),
);

const RESTING: RestStats = {
  obstacle: null,
  resting: true,
  rested_pct: 83.6,
  keyframe_interval: 1,
  awake_cpu: 9.68,
  resting_cpu: 3.16,
};

/** Open the settings of all cameras, or of one, while cameras rest like this. */
async function openSettings(
  app: FrigateApp,
  rest: Record<string, RestStats | null>,
  camera?: string,
) {
  const { page } = app;
  const cameras = Object.fromEntries(
    Object.entries(rest).map(([name, stats]) => [name, { rest: stats }]),
  );

  await page.route("**/api/config/schema.json", (route) =>
    route.fulfill({ json: CONFIG_SCHEMA }),
  );
  await page.route("**/api/config/raw_paths", (route) =>
    route.fulfill({ json: {} }),
  );
  await page.route("**/api/stats", (route) =>
    route.fulfill({ json: statsFactory({ cameras } as never) }),
  );
  await app.goto(
    camera
      ? `/settings?page=cameraDetect&camera=${camera}`
      : "/settings?page=globalDetect",
  );

  const saver = page.locator("#pageRoot").filter({ hasText: "CPU saver" });
  await expect(
    saver.getByRole("switch", { name: "Rest while nothing moves" }),
  ).toBeVisible();
  return saver;
}

test.describe("resting cameras @medium @mobile", () => {
  test("tell how much a camera rests and saves", async ({ frigateApp }) => {
    const settings = await openSettings(
      frigateApp,
      { front_door: RESTING },
      "front_door",
    );

    await expect(
      settings.getByText(
        "Rested 84% of the time lately. Its video takes 3.2% of a CPU core then, instead of 9.7%.",
      ),
    ).toBeVisible();
  });

  test("tell that a camera is able to rest, but hasn't", async ({
    frigateApp,
  }) => {
    const settings = await openSettings(
      frigateApp,
      { front_door: { ...RESTING, resting: false, rested_pct: 0 } },
      "front_door",
    );

    await expect(settings.getByText("Hasn't rested lately")).toBeVisible();
  });

  test("tell what keeps a camera from resting", async ({ frigateApp }) => {
    const reasons: Partial<Record<RestObstacle, string>> = {
      keyframes:
        "only has a keyframe every 4 s, and the longest delay is 1 s. Set a shorter I-frame (keyframe) interval in the camera itself",
      hardware: "isn't decoded by the CPU",
      autotracking: "follows objects with its motor",
      arguments: "uses its own ffmpeg arguments",
      decoder: "wasn't able to decode the video itself",
    };

    for (const [obstacle, reason] of Object.entries(reasons)) {
      const stats = { ...RESTING, rested_pct: 0, keyframe_interval: 4.02 };
      const settings = await openSettings(
        frigateApp,
        { front_door: { ...stats, obstacle: obstacle as RestObstacle } },
        "front_door",
      );

      await expect(settings.getByText(reason)).toBeVisible();
    }
  });

  test("sum up all cameras", async ({ frigateApp }) => {
    const settings = await openSettings(frigateApp, {
      front_door: RESTING,
      backyard: { ...RESTING, rested_pct: 50 },
      garage: { ...RESTING, rested_pct: 0, obstacle: "keyframes" },
    });

    await expect(
      settings.getByText(
        "2 cameras rested 67% of the time lately, on average. 1 camera can't rest. Its own settings tell why.",
      ),
    ).toBeVisible();
  });

  test("say nothing where cameras aren't meant to rest", async ({
    frigateApp,
  }) => {
    const settings = await openSettings(
      frigateApp,
      { front_door: null },
      "front_door",
    );

    await expect(settings.getByText("lately")).toHaveCount(0);
  });
});
