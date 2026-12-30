/**
 * Auth and role tests -- HIGH tier.
 *
 * Admin access to /system, /config, /logs; viewer access denied
 * markers (via i18n heading, not a data-testid we don't own);
 * viewer nav restrictions; all-routes smoke.
 */

import { test, expect, type FrigateApp } from "../fixtures/frigate-test";
import { systemTab } from "../helpers/system-tabs";
import { adminProfile, viewerProfile } from "../fixtures/mock-data/profile";

test.describe("Auth — admin access @high", () => {
  test("admin /system renders general tab", async ({ frigateApp }) => {
    await frigateApp.goto("/system");
    await expect(systemTab(frigateApp, "general")).toBeVisible({
      timeout: 15_000,
    });
  });

  test("admin /config renders Monaco editor", async ({ frigateApp }) => {
    await frigateApp.goto("/config");
    await expect(
      frigateApp.page
        .locator(".monaco-editor, [data-keybinding-context]")
        .first(),
    ).toBeVisible({ timeout: 15_000 });
  });

  test("admin /logs renders frigate tab", async ({ frigateApp }) => {
    await frigateApp.goto("/logs");
    await expect(systemTab(frigateApp, "frigate")).toBeVisible({
      timeout: 5_000,
    });
  });
});

test.describe("Auth — viewer restrictions @high", () => {
  for (const path of ["/system", "/config", "/logs"]) {
    test(`viewer on ${path} sees AccessDenied`, async ({ frigateApp }) => {
      await frigateApp.installDefaults({ profile: viewerProfile() });
      await frigateApp.page.goto(path);
      await frigateApp.page.waitForSelector("#pageRoot", { timeout: 10_000 });
      await expect(
        frigateApp.page.getByRole("heading", {
          level: 2,
          name: /access denied/i,
        }),
      ).toBeVisible({ timeout: 10_000 });
    });
  }

  test("viewer sees cameras on /", async ({ frigateApp }) => {
    await frigateApp.installDefaults({ profile: viewerProfile() });
    await frigateApp.page.goto("/");
    await expect(
      frigateApp.page.locator("[data-camera='front_door']"),
    ).toBeVisible({ timeout: 10_000 });
  });

  test("viewer sees severity tabs on /review", async ({ frigateApp }) => {
    await frigateApp.installDefaults({ profile: viewerProfile() });
    await frigateApp.page.goto("/review");
    await expect(frigateApp.page.getByLabel("Alerts")).toBeVisible({
      timeout: 10_000,
    });
  });

  test("viewer can access all non-admin routes without AccessDenied", async ({
    frigateApp,
  }) => {
    await frigateApp.installDefaults({ profile: viewerProfile() });
    const routes = ["/", "/review", "/explore", "/export", "/settings"];
    for (const route of routes) {
      await frigateApp.page.goto(route);
      await frigateApp.page.waitForSelector("#pageRoot", { timeout: 10_000 });
      await expect(
        frigateApp.page.getByRole("heading", {
          level: 2,
          name: /access denied/i,
        }),
      ).toHaveCount(0);
    }
  });
});

test.describe("Auth — viewer nav restrictions (desktop) @high", () => {
  test.skip(({ frigateApp }) => frigateApp.isMobile, "Sidebar only on desktop");

  test("viewer sidebar hides admin routes", async ({ frigateApp }) => {
    await frigateApp.installDefaults({ profile: viewerProfile() });
    await frigateApp.page.goto("/");
    await frigateApp.page.waitForSelector("#pageRoot", { timeout: 10_000 });
    for (const href of ["/system", "/config", "/logs"]) {
      await expect(
        frigateApp.page.locator(`aside a[href='${href}']`),
      ).toHaveCount(0);
    }
  });
});

test.describe("Auth — all routes smoke @high @mobile", () => {
  test("every common route renders #pageRoot", async ({ frigateApp }) => {
    for (const route of ["/", "/review", "/explore", "/export", "/settings"]) {
      await frigateApp.goto(route);
      await expect(frigateApp.page.locator("#pageRoot")).toBeVisible({
        timeout: 10_000,
      });
    }
  });
});

test.describe("Auth: login redirect @high", () => {
  // 401 on /profile is how the app learns that a login is required
  test.use({ expectedErrors: [/401/] });

  async function requireLogin(frigateApp: FrigateApp) {
    let loggedIn = false;
    await frigateApp.page.route("**/api/profile", (route) =>
      loggedIn
        ? route.fulfill({ json: adminProfile() })
        : route.fulfill({ status: 401, body: "" }),
    );
    await frigateApp.page.route("**/api/login", (route) => {
      loggedIn = true;
      return route.fulfill({ json: {} });
    });
    await frigateApp.page.route("**/api/auth/first_time_login", (route) =>
      route.fulfill({ json: { admin_first_time_login: false } }),
    );
  }

  async function logIn(frigateApp: FrigateApp) {
    await frigateApp.page.getByLabel("Username").fill("admin");
    await frigateApp.page.getByLabel("Password").fill("password");
    await frigateApp.page.getByRole("button", { name: "Login" }).click();
  }

  test("returns to the requested url after logging in", async ({
    frigateApp,
  }) => {
    await requireLogin(frigateApp);
    await frigateApp.page.goto("/explore?labels=person");
    await expect(frigateApp.page).toHaveURL(
      `/login?redirect=${encodeURIComponent("/explore?labels=person")}`,
    );

    await logIn(frigateApp);
    await expect(frigateApp.page).toHaveURL("/explore?labels=person");
    await expect(frigateApp.page.locator("#pageRoot")).toBeVisible({
      timeout: 10_000,
    });
  });

  test("goes home after logging in from the home page", async ({
    frigateApp,
  }) => {
    await requireLogin(frigateApp);
    await frigateApp.page.goto("/");
    await expect(frigateApp.page).toHaveURL("/login");

    await logIn(frigateApp);
    await expect(frigateApp.page).toHaveURL("/");
  });

  for (const target of ["https://example.com/", "//example.com/"]) {
    test(`ignores a redirect to another site (${target})`, async ({
      frigateApp,
    }) => {
      await requireLogin(frigateApp);
      await frigateApp.page.goto(
        `/login?redirect=${encodeURIComponent(target)}`,
      );

      await logIn(frigateApp);
      await expect(frigateApp.page).toHaveURL("/");
    });
  }
});

test.describe("Login page @high @mobile", () => {
  test("tells about a wrong password without covering the fields", async ({
    page,
  }) => {
    await page.route("**/api/login", (route) => route.fulfill({ status: 401 }));
    await page.goto("/login.html");
    const user = page.getByLabel(/user/i);
    await user.fill("admin");
    await page.getByLabel(/password/i).fill("wrong");
    await page.getByRole("button", { name: "Login" }).click();

    const message = page.locator("[data-sonner-toast]");
    await expect(message).toContainText("Login failed");
    await expect(message).toHaveCSS("opacity", "1");
    // it slides in from the top
    await expect
      .poll(async () => {
        const [at, field] = [
          await message.boundingBox(),
          await user.boundingBox(),
        ];
        return at!.y >= 0 && at!.y + at!.height < field!.y;
      })
      .toBe(true);
  });

  test("second factor fits the narrowest phones", async ({ page }) => {
    await page.setViewportSize({ width: 320, height: 640 });
    await page.route("**/api/login", (route) =>
      route.fulfill({
        status: 202,
        json: {
          requires_2fa: true,
          challenge: "c",
          methods: ["totp", "webauthn"],
        },
      }),
    );
    await page.goto("/login.html");
    await page.getByLabel(/user/i).fill("admin");
    await page.getByLabel(/password/i).fill("right");
    await page.getByRole("button", { name: "Login" }).click();

    // the passkey is offered first
    await page.getByText("Use authenticator code").click();
    const digits = page.locator("input[autocomplete=one-time-code]");
    await expect(digits).toHaveCount(6);
    for (const part of [
      digits.last(),
      page.getByText("Use a recovery code"),
      page.getByRole("button", { name: "Verify and sign in" }),
    ]) {
      const { x, width } = (await part.boundingBox())!;
      // inside of the card
      expect(x + width).toBeLessThanOrEqual(320 - 24);
    }
  });
});

test.describe("Auth — staying logged in @high @mobile", () => {
  test.use({ expectedErrors: [/401|api\/login/] });

  /** The login page of a server that lets one stay logged in for some days. */
  async function openLogin(app: FrigateApp, days?: number) {
    const { page } = app;
    const sent: Record<string, unknown>[] = [];
    await page.route("**/api/auth/first_time_login", (route) =>
      route.fulfill({
        json: { admin_first_time_login: false, keep_logged_in_days: days },
      }),
    );
    await page.route("**/api/login", (route) => {
      sent.push(route.request().postDataJSON());
      return route.fulfill({ status: 401, json: { message: "Login failed" } });
    });
    await page.goto("/login.html");
    await page.getByLabel("Username").fill("admin");
    await page.getByLabel("Password").fill("made-up");
    return { sent, keep: page.getByLabel("Keep me logged in") };
  }

  test("is chosen when logging in, and remembered", async ({ frigateApp }) => {
    const { page, isMobile } = frigateApp;
    const { sent, keep } = await openLogin(frigateApp, 120);
    await expect(page.getByText("haven't used it for 120 days")).toBeVisible();
    // a phone is one's own, a computer may not be
    await expect(keep).toBeChecked({ checked: isMobile });
    await page.getByRole("button", { name: "Login" }).click();
    await expect.poll(() => sent.at(-1)?.keep_logged_in).toBe(isMobile);

    await page.getByText("Keep me logged in").click();
    await expect(keep).toBeChecked({ checked: !isMobile });
    await page.getByRole("button", { name: "Login" }).click();
    await expect.poll(() => sent.at(-1)?.keep_logged_in).toBe(!isMobile);

    await page.reload();
    await expect(keep).toBeChecked({ checked: !isMobile });
  });

  test("isn't offered if it's turned off", async ({ frigateApp }) => {
    const { page } = frigateApp;
    const { sent, keep } = await openLogin(frigateApp, 0);
    await expect(keep).toHaveCount(0);
    await page.getByRole("button", { name: "Login" }).click();
    await expect.poll(() => sent.at(-1)?.keep_logged_in).toBe(false);
  });

  test("ends everywhere once somebody says so", async ({ frigateApp }) => {
    const { page } = frigateApp;
    const loggedOut: string[] = [];
    await page.route("**/api/users", (route) =>
      route.fulfill({
        json: [
          { username: "admin", role: "admin" },
          { username: "gran", role: "viewer" },
        ],
      }),
    );
    await page.route("**/api/users/*/logout", (route) => {
      loggedOut.push(route.request().url().split("/").at(-2)!);
      return route.fulfill({ json: { success: true } });
    });
    await frigateApp.goto("/settings?page=users");
    const row = page.getByRole("row").filter({ hasText: "gran" });
    await row.getByRole("button", { name: "Log out everywhere" }).click();
    const dialog = page.getByRole("alertdialog");
    await expect(dialog).toContainText("The password stays the same.");
    await dialog.getByRole("button", { name: "Cancel" }).click();
    expect(loggedOut).toEqual([]);

    await row.getByRole("button", { name: "Log out everywhere" }).click();
    await dialog.getByRole("button", { name: "Log out everywhere" }).click();
    await expect(
      page.getByText("gran is logged out on all devices").first(),
    ).toBeVisible();
    expect(loggedOut).toEqual(["gran"]);
  });
});
