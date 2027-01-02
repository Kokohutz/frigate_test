/** What vehicles and animals look like: in Explore, and in rules for messages. */
import type { Page } from "@playwright/test";
import { expect, type FrigateApp, test } from "../fixtures/frigate-test";
import { MessageServer, openMessages, TELEGRAM } from "../helpers/messages";
import { LOOKS, looksOf } from "../../src/lib/looks";

const START = 1780677009;

const seen = (
  id: string,
  label: string,
  data: Record<string, unknown>,
  sub_label: string | null = null,
) => ({
  ...{ id, label, sub_label, camera: "front_door", zones: [] },
  ...{ start_time: START, end_time: START + 20, false_positive: false },
  ...{ has_clip: true, has_snapshot: true, thumbnail: "", plus_id: null },
  data: {
    ...{ type: "object", score: 0.87, top_score: 0.9, path_data: [] },
    ...{ box: [0.1, 0.1, 0.2, 0.2], region: [0, 0, 1, 1], ...data },
  },
});

const EVENTS = [
  seen("pickup", "car", {
    looks: { vehicle_color: "red", vehicle_type: "pickup" },
  }),
  seen("bike", "motorcycle", { looks: { vehicle_color: "blue" } }),
  seen("fox", "dog", { looks: { animal: "fox" } }),
  seen("plate", "car", {
    looks: { vehicle_color: "white", vehicle_type: "van" },
    recognized_license_plate: "ABC123",
  }),
  seen("somebody", "person", {}),
];

/** Open Explore with vehicles and animals, and get what it asks the server for. */
async function openExplore(
  app: FrigateApp,
  address = "/explore?cameras=front_door",
  isEnabled = true,
) {
  const asked: URLSearchParams[] = [];
  await app.installDefaults({
    config: {
      picture_search: { enabled: isEnabled },
      cameras: {
        front_door: { objects: { track: ["person", "car", "motorcycle"] } },
        backyard: { objects: { track: ["person", "dog"] } },
      },
    },
  });
  await app.page.route(/\/api\/events\?/, (route) => {
    asked.push(new URL(route.request().url()).searchParams);
    return route.fulfill({ json: EVENTS });
  });
  await app.goto(address);
  return asked;
}

const group = (page: Page, name: string) =>
  page.getByRole("toolbar", { name, exact: true });

test.describe("Looks — in Explore @high @mobile", () => {
  test("are on the pictures", async ({ frigateApp }) => {
    const { page } = frigateApp;
    await openExplore(frigateApp);

    for (const [text, count] of [
      ["87% (Red pickup)", 1],
      ["87% (Blue)", 1],
      ["87% (Fox)", 1],
      // there's only room for one of them
      ["87% (ABC123)", 1],
      ["White van", 0],
    ] as const) {
      await expect(page.getByText(text)).toHaveCount(count);
    }
  });

  test("are in the details", async ({ frigateApp }) => {
    const { page } = frigateApp;
    await openExplore(frigateApp);
    await page.getByText("87% (ABC123)").click();
    await expect(page.getByText("Looks like", { exact: true })).toBeVisible();
    await expect(page.getByText("White van", { exact: true })).toBeVisible();
  });

  test("can be filtered", async ({ frigateApp }) => {
    const { page } = frigateApp;
    const asked = await openExplore(frigateApp);
    await page.getByLabel("More Filters").first().click();
    await group(page, "Color").getByRole("button", { name: "Red" }).click();
    await group(page, "Color").getByRole("button", { name: "Blue" }).click();
    await group(page, "Type of vehicle")
      .getByRole("button", { name: "Pickup" })
      .click();
    await expect(group(page, "Animal")).toHaveCount(
      // that camera looks for none
      0,
    );
    await page.getByRole("button", { name: "Apply" }).click();
    await expect.poll(() => asked.at(-1)?.get("looks")).toBe("red,blue,pickup");
    await expect(page).toHaveURL(/looks=red(,|%2C)blue(,|%2C)pickup/);

    // and everything again
    await page.getByLabel("More Filters").first().click();
    await expect(
      group(page, "Color").getByRole("button", { name: "Red" }),
    ).toHaveAttribute("aria-pressed", "true");
    await page
      .getByRole("button", { name: "Reset filters to default values" })
      .click();
    await expect(
      group(page, "Color").getByRole("button", { name: "Red" }),
    ).toHaveAttribute("aria-pressed", "false");
    await page.getByRole("button", { name: "Apply" }).click();
    await expect.poll(() => asked.at(-1)?.get("looks")).toBeNull();
  });

  test("offers animals if a camera looks for them", async ({ frigateApp }) => {
    const { page } = frigateApp;
    await openExplore(frigateApp, "/explore?cameras=backyard");
    await page.getByLabel("More Filters").first().click();
    await expect(
      group(page, "Animal").getByRole("button", { name: "Wild boar" }),
    ).toBeVisible();
    await expect(group(page, "Color")).toHaveCount(0);
  });

  test("offers nothing that nobody finds out", async ({ frigateApp }) => {
    const { page } = frigateApp;
    // but what's in a link can be taken back
    await openExplore(frigateApp, "/explore?looks=fox", false);
    await page.getByLabel("More Filters").first().click();
    await expect(group(page, "Color")).toHaveCount(0);
    await group(page, "Animal").getByRole("button", { name: "Fox" }).click();
    await expect(group(page, "Animal")).toHaveCount(0);
  });
});

test.describe("Looks — in messages @high @mobile", () => {
  test("can be what a rule is about", async ({ frigateApp }) => {
    const server = new MessageServer(
      { rules: [{ name: "Sam" }], channels: TELEGRAM },
      {
        picture_search: { enabled: true },
        cameras: {
          front_door: { objects: { track: ["person", "car", "dog"] } },
        },
      },
    );
    const messages = await openMessages(frigateApp, server);
    const { page } = messages;
    await messages.button("Add another").click();
    await page.getByRole("menuitem", { name: "Something else" }).click();
    // nobody has to think about that for everything else
    await expect(group(page, "Color")).toHaveCount(0);
    await messages.chip("Who or what", "Person").click();
    await expect(group(page, "Color")).toHaveCount(0);
    await messages.chip("Who or what", "Person").click();
    await messages.chip("Who or what", "Car").click();
    await messages.chip("Color", "Red").click();
    await messages.chip("Type of vehicle", "Pickup").click();
    await expect(page.getByText(/only after it has left/)).toBeVisible();
    await expect(messages.nameField).toHaveAttribute(
      "placeholder",
      "Car (Red, Pickup)",
    );
    await messages.button("Save").click();
    await expect(messages.rule("Car (Red, Pickup)")).toBeVisible();
    expect(server.settings.rules[1]).toMatchObject({
      ...{ objects: ["car"], looks: ["red", "pickup"] },
    });
  });
});

test("Looks — each of them is only in one list @high @mobile", () => {
  const all = Object.values(LOOKS).flat();
  expect(new Set(all).size).toBe(all.length);
  expect(looksOf(["person"])).toEqual([]);
  expect(looksOf(["person", "truck"])).toEqual([
    "vehicle_color",
    "vehicle_type",
  ]);
  expect(looksOf(["bird"])).toEqual(["animal"]);
});
