/** A page that was open while Frigate got an update asks for a reload. */
import { test, expect } from "../fixtures/frigate-test";
import type { WebSocketRoute } from "@playwright/test";

test.describe("page that is older than the server @medium @mobile", () => {
  test("it asks for a reload after an update", async ({ frigateApp }) => {
    const { page } = frigateApp;
    let version = "0.17.0-1234567";
    let socket: WebSocketRoute | null = null;
    await page.route("**/api/version", (route) =>
      route.fulfill({ body: version }),
    );
    await page.routeWebSocket("**/ws", (route) => {
      socket = route;
    });
    const reconnect = async () => {
      const answer = page.waitForResponse("**/api/version");
      await socket!.close();
      await answer;
    };

    const firstAnswer = page.waitForResponse("**/api/version");
    await frigateApp.goto("/review");
    await firstAnswer;
    const hint = page.getByTestId("outdated-page");

    // only the connection was gone
    await reconnect();
    await expect(hint).toHaveCount(0);

    version = "0.17.0-7654321";
    await reconnect();
    await expect(hint).toContainText("Frigate was updated");

    const box = (await hint.boundingBox())!;
    const { width, height } = page.viewportSize()!;
    expect(box.x).toBeGreaterThanOrEqual(0);
    expect(box.x + box.width).toBeLessThanOrEqual(width);
    expect(box.y + box.height).toBeLessThanOrEqual(
      height - (frigateApp.isMobile ? 48 : 32),
    );

    const load = page.waitForEvent("load");
    await hint.getByRole("button", { name: "Reload" }).click();
    await load;
    await expect(page.locator("#pageRoot")).toBeVisible();
    await expect(hint).toHaveCount(0);
  });
});
