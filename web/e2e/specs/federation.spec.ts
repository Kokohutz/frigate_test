/** Other instances of Frigate, each with what it says about itself. */
import type { Page } from "@playwright/test";
import { test, expect, type FrigateApp } from "../fixtures/frigate-test";
import { configFactory } from "../fixtures/mock-data/config";

type Instance = { name?: string; url: string; token?: string };

const CABIN = { name: "Cabin", url: "https://cabin.example.com" };
const GARAGE = { name: "Garage", url: "https://garage.example.com" };

/** Keeps the list of instances the way the server does: by their place. */
class Hub {
  /** Why it doesn't save anything. */
  refusal: string | null = null;
  /** The instances that can't be reached. */
  readonly offline: string[] = [];

  constructor(public instances: Instance[] = []) {}

  async open(app: FrigateApp) {
    await app.installDefaults();
    await this.install(app.page);
    await app.goto("/federation");
  }

  private async install(page: Page) {
    let isEnabled = this.instances.length > 0;

    await page.route("**/api/config", (route) =>
      route.fulfill({
        json: configFactory({
          federation: {
            enabled: isEnabled,
            instances: this.instances.map(({ name = "", url }) => ({
              name,
              url,
            })),
          },
        } as object),
      }),
    );
    await page.route("**/api/federation/instances", (route) =>
      route.fulfill({
        json: this.instances.map(({ name, url }) => ({
          _url: url,
          ...(name && { _name: name }),
          ...(this.offline.includes(url)
            ? { _healthy: false, _error: "All connection attempts failed" }
            : { _healthy: true, cameras: { front: {}, back: {} } }),
        })),
      }),
    );
    await page.route("**/api/config/set", async (route) => {
      if (this.refusal) {
        return route.fulfill({
          status: 400,
          json: { success: false, message: this.refusal },
        });
      }

      const { requires_restart, config_data } = route.request().postDataJSON();
      const { enabled, instances } = config_data.federation;
      expect(requires_restart).toBe(0);
      isEnabled = enabled;

      for (const [index, instance] of Object.entries(instances)) {
        this.instances = instance
          ? Object.assign([...this.instances], { [index]: instance })
          : this.instances.filter((_, place) => place != Number(index));
      }

      await route.fulfill({ json: { success: true } });
    });
  }
}

async function add(page: Page, { name, url, token }: Instance) {
  const dialog = page.getByRole("dialog");
  await dialog.getByLabel("Name").fill(name ?? "");
  await dialog.getByLabel("URL").fill(url);
  await dialog.getByLabel("Bearer token").fill(token ?? "");
  await dialog.getByRole("button", { name: "Add instance" }).click();
}

const card = (page: Page, { name }: { name: string }) =>
  page
    .locator("div.bg-background_alt")
    .filter({ has: page.getByRole("link", { name, exact: true }) });

test.describe("Federated instances @mobile", () => {
  test("adds the first instance", async ({ frigateApp }) => {
    const { page } = frigateApp;
    const hub = new Hub();
    await hub.open(frigateApp);

    await page.getByRole("button", { name: "Add your first instance" }).click();
    await add(page, { ...CABIN, token: "made-up" });

    await expect(page.getByText('Instance "Cabin" added')).toBeVisible();
    await expect(page.getByRole("dialog")).toHaveCount(0);
    await expect(card(page, CABIN)).toContainText("Online");
    await expect(card(page, CABIN)).toContainText("2 cameras");
    expect(hub.instances).toEqual([{ ...CABIN, token: "made-up" }]);
  });

  test("keeps what somebody else has added meanwhile", async ({
    frigateApp,
  }) => {
    const { page } = frigateApp;
    const hub = new Hub([{ ...CABIN, token: "made-up" }]);
    await hub.open(frigateApp);
    await expect(card(page, CABIN)).toBeVisible();

    const office = { name: "Office", url: "https://office.example.com" };
    hub.instances = [...hub.instances, office];
    await page.getByRole("button", { name: "Add instance" }).click();
    await add(page, GARAGE);

    await expect(card(page, GARAGE)).toBeVisible();
    await expect(card(page, office)).toBeVisible();
    expect(hub.instances).toEqual([
      { ...CABIN, token: "made-up" },
      office,
      GARAGE,
    ]);
  });

  test("removes the right one", async ({ frigateApp }) => {
    const { page } = frigateApp;
    const hub = new Hub([CABIN, GARAGE, { url: "https://nameless.example" }]);
    await hub.open(frigateApp);

    // somebody else has removed the first one, so all others have moved up
    await expect(card(page, GARAGE)).toBeVisible();
    hub.instances = hub.instances.slice(1);

    await page.getByRole("button", { name: "Remove Garage" }).click();
    const question = page.getByRole("alertdialog");
    await expect(question).toContainText("Remove Garage?");
    await question.getByRole("button", { name: "Remove" }).click();

    await expect(page.getByText('Instance "Garage" removed')).toBeVisible();
    await expect(card(page, GARAGE)).toHaveCount(0);
    await expect(card(page, CABIN)).toHaveCount(0);
    expect(hub.instances).toEqual([{ url: "https://nameless.example" }]);

    await page
      .getByRole("button", { name: "Remove https://nameless.example" })
      .click();
    await question.getByRole("button", { name: "Remove" }).click();
    await expect(page.getByText("No federated instances yet")).toBeVisible();
  });

  test("removes nothing if the answer is no", async ({ frigateApp }) => {
    const { page } = frigateApp;
    const hub = new Hub([CABIN]);
    await hub.open(frigateApp);

    await page.getByRole("button", { name: "Remove Cabin" }).click();
    await page.getByRole("button", { name: "Cancel" }).click();
    await expect(page.getByRole("alertdialog")).toHaveCount(0);
    await expect(card(page, CABIN)).toBeVisible();
    expect(hub.instances).toEqual([CABIN]);
  });

  test("is in the menu", async ({ frigateApp }) => {
    const { page, isMobile } = frigateApp;
    await frigateApp.installDefaults();
    await frigateApp.goto("/review");

    if (isMobile) {
      await page.getByRole("button", { name: "Settings" }).last().click();
    }

    await page.getByRole("link", { name: "Federation" }).click();
    await expect(page).toHaveURL(/\/federation$/);
    await expect(
      page.getByRole("heading", { name: "Federated instances" }),
    ).toBeVisible();
  });

  test("says why an instance can't be reached", async ({ frigateApp }) => {
    const { page } = frigateApp;
    const hub = new Hub([CABIN, GARAGE]);
    hub.offline.push(GARAGE.url);
    await hub.open(frigateApp);

    await expect(card(page, GARAGE)).toContainText("Offline");
    await expect(card(page, GARAGE)).toContainText(
      "All connection attempts failed",
    );
    await expect(card(page, GARAGE)).not.toContainText("cameras");
    await expect(card(page, CABIN)).toContainText("Online");
  });
});

test.describe("Federated instances that can't be saved @mobile", () => {
  test.use({ expectedErrors: [/status of 400/] });

  test("says why, and keeps what was typed", async ({ frigateApp }) => {
    const { page } = frigateApp;
    const hub = new Hub([CABIN]);
    hub.refusal = "Another process is currently updating the config.";
    await hub.open(frigateApp);

    await page.getByRole("button", { name: "Add instance" }).click();
    await add(page, GARAGE);
    await expect(
      page.getByText(`Failed to add instance: ${hub.refusal}`),
    ).toBeVisible();
    await expect(page.getByLabel("URL")).toHaveValue(GARAGE.url);

    await page.getByRole("button", { name: "Cancel" }).click();
    await expect(page.getByRole("dialog")).toHaveCount(0);
    await page.getByRole("button", { name: "Remove Cabin" }).click();
    await page
      .getByRole("alertdialog")
      .getByRole("button", { name: "Remove" })
      .click();
    await expect(
      page.getByText(`Failed to remove instance: ${hub.refusal}`),
    ).toBeVisible();
    await expect(card(page, CABIN)).toBeVisible();
  });
});
