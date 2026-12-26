/**
 * Notifications on this device -- MEDIUM tier.
 *
 * What the browser allows, what the server knows about the device, and what they see
 * who register it or don't want it any longer.
 */
import type { Locator } from "@playwright/test";
import { test, expect, type FrigateApp } from "../../fixtures/frigate-test";
import { viewerProfile } from "../../fixtures/mock-data/profile";
import { allowPush, MessageServer, openMessages } from "../../helpers/messages";

const EMAIL = { notifications: { email: "test@example.invalid" } };

const REGISTER = "Register This Device";
const UNREGISTER = "Unregister This Device";

/** Open the page about them, as an admin by default. */
async function openNotifications(
  app: FrigateApp,
  server: MessageServer,
  profile?: Parameters<typeof openMessages>[2],
) {
  const { page } = await openMessages(app, server, {
    path: "/settings?page=notifications",
    ...profile,
  });
  const button = (name: string): Locator =>
    page.getByRole("button", { name, exact: true });
  return { page, button };
}

test.describe("Notifications on this device @medium @mobile", () => {
  test("can be had and given up", async ({ frigateApp }) => {
    await allowPush(frigateApp.page);
    const server = new MessageServer({}, EMAIL);
    const { page, button } = await openNotifications(frigateApp, server);
    await expect(button("Send a test notification")).toHaveCount(0);
    await button(REGISTER).click();
    await expect(
      page.getByText("This device gets notifications from now on."),
    ).toBeVisible();
    await expect(button("Send a test notification")).toBeVisible();
    expect(server.devices.size).toBe(1);

    await button(UNREGISTER).click();
    await expect(button(REGISTER)).toBeVisible();
    // it would go on sending them otherwise
    expect(server.devices.size).toBe(0);
  });

  test("are off if the server doesn't know about it", async ({
    frigateApp,
  }) => {
    await allowPush(frigateApp.page);
    const server = new MessageServer({}, EMAIL);
    const { page, button } = await openNotifications(frigateApp, server);
    await button(REGISTER).click();
    await expect(button(UNREGISTER)).toBeVisible();

    // like after Frigate was set up anew
    server.devices.clear();
    await page.goto("/settings?page=notifications");
    await expect(button(REGISTER)).toBeEnabled();
    await expect(button(UNREGISTER)).toHaveCount(0);
    await button(REGISTER).click();
    await expect(button(UNREGISTER)).toBeVisible();
    expect(server.devices.size).toBe(1);
  });

  test("tell if the browser blocks them", async ({ frigateApp }) => {
    await frigateApp.page.addInitScript(() =>
      Object.defineProperty(Notification, "permission", { value: "denied" }),
    );
    const { page, button } = await openNotifications(
      frigateApp,
      new MessageServer({}, EMAIL),
    );
    await expect(
      page.getByText("This browser blocks notifications from Frigate."),
    ).toBeVisible();
    await expect(button(REGISTER)).toBeDisabled();
  });

  test("lead to messages about something specific", async ({ frigateApp }) => {
    const { page } = await openNotifications(frigateApp, new MessageServer());
    await page.getByRole("link", { name: "Set up messages" }).click();
    await expect(page.getByText("Tell me when…")).toBeVisible();
  });

  test("are all that viewers can set up", async ({ frigateApp }) => {
    await allowPush(frigateApp.page);
    const server = new MessageServer({}, EMAIL);
    const { page, button } = await openNotifications(frigateApp, server, {
      profile: viewerProfile(),
    });
    await expect(button(REGISTER)).toBeEnabled();
    await expect(page.getByText("Something specific")).toHaveCount(0);
    await expect(page.getByLabel("Email")).toHaveCount(0);
    await button(REGISTER).click();
    await expect(button(UNREGISTER)).toBeVisible();
    // that would go to everybody
    await expect(button("Send a test notification")).toHaveCount(0);
  });

  test.describe("if the server doesn't take it", () => {
    test.use({ expectedErrors: [/500 .*notifications\/register/] });

    test("stay off", async ({ frigateApp }) => {
      await allowPush(frigateApp.page);
      const { page, button } = await openNotifications(
        frigateApp,
        new MessageServer({}, EMAIL),
      );
      await page.route("**/api/notifications/register", (route) =>
        route.fulfill({ status: 500, json: { success: false } }),
      );
      await button(REGISTER).click();
      await expect(
        page.getByText("Failed to save notification registration."),
      ).toBeVisible();
      await expect(button(REGISTER)).toBeEnabled();
      // the browser doesn't keep what nobody uses
      expect(
        await page.evaluate(async () => {
          const [worker] = await navigator.serviceWorker.getRegistrations();
          return worker?.pushManager.getSubscription() ?? null;
        }),
      ).toBeNull();
    });
  });
});
