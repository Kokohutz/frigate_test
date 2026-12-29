/** The live picture that shows what counts as motion while it's changed. */
import { readFileSync } from "node:fs";
import { expect, type FrigateApp, test } from "../../fixtures/frigate-test";

const SCHEMA = JSON.parse(
  readFileSync("e2e/fixtures/mock-data/config-schema.json", "utf-8"),
);
const PATH = "/api/builder/motion_trial/front_door";

/** Opens the page, and collects what the server is told to try. */
async function open(app: FrigateApp, address: string) {
  const { page } = app;
  const calls: unknown[] = [];
  await app.installDefaults({ configSchema: SCHEMA });
  await page.route(`**${PATH}`, async (route) => {
    const request = route.request();
    calls.push(request.method() === "POST" ? request.postDataJSON() : "stop");
    await route.fulfill({ json: { success: true } });
  });
  await app.goto(`/settings?page=${address}`);
  return calls;
}

test.describe("Motion settings @medium @mobile", () => {
  test("are tried out on the camera before they are saved", async ({
    frigateApp,
  }) => {
    const { page } = frigateApp;
    const calls = await open(frigateApp, "cameraMotion&camera=front_door");
    const picture = page.getByText("The boxes are what counts as motion");
    const threshold = page.getByRole("slider").first();
    await expect(picture).toBeVisible();
    await expect(threshold).toHaveAttribute("aria-valuenow", "30");
    expect(calls).toEqual([]);

    await threshold.press("ArrowRight");
    await threshold.press("ArrowRight");
    // only where the slider stays
    await expect
      .poll(() => calls)
      .toEqual([{ threshold: 32, contour_area: 10, improve_contrast: true }]);

    await page.getByRole("button", { name: "Undo" }).click();
    await expect.poll(() => calls.slice(1)).toEqual(["stop"]);
  });

  test("go back when somebody leaves", async ({ frigateApp }) => {
    const { page } = frigateApp;
    const calls = await open(frigateApp, "cameraMotion&camera=front_door");
    await page.getByRole("switch", { name: "Improve contrast" }).click();
    await expect
      .poll(() => calls)
      .toEqual([{ threshold: 30, contour_area: 10, improve_contrast: false }]);

    await page.getByRole("radio", { name: "All cameras" }).click();
    await expect.poll(() => calls.slice(1)).toEqual(["stop"]);
    await expect(
      page.getByText("The boxes are what counts as motion"),
    ).toHaveCount(0);
  });
});
