/**
 * What the server has learned about what's usual in front of the cameras -- MEDIUM tier.
 *
 * The review settings show it for each camera. They also list what somebody has called
 * normal, and can make a camera learn anew.
 */
import { readFileSync } from "node:fs";
import { dirname, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { test, expect, type FrigateApp } from "../../fixtures/frigate-test";
import { habitBetween, HabitServer, someHabits } from "../../helpers/unusual";
import type { Habits } from "../../../src/hooks/use-habits";
import { daysKnown, hoursOfDay, levelOf } from "../../../src/lib/usual-hours";

const CONFIG_SCHEMA = JSON.parse(
  readFileSync(
    resolve(
      dirname(fileURLToPath(import.meta.url)),
      "../../fixtures/mock-data/config-schema.json",
    ),
    "utf-8",
  ),
);

/** Open the review settings of a camera, or of all cameras. */
async function open(
  app: FrigateApp,
  camera: string | null,
  habits: Habits = someHabits(),
) {
  const { page } = app;
  const server = new HabitServer(habits);
  await app.installDefaults({
    configSchema: CONFIG_SCHEMA,
    // where a new hour starts when it's half past in UTC
    config: { ui: { timezone: "Asia/Kolkata", time_format: "24hour" } },
  });
  await server.install(page);
  await page.route("**/api/config/raw_paths", (route) =>
    route.fulfill({ json: {} }),
  );
  await app.goto(
    camera
      ? `/settings?page=cameraReview&camera=${camera}`
      : "/settings?page=globalReview",
  );
  await expect(
    page.getByRole("switch", { name: "Point out what's unusual" }),
  ).toBeVisible();
  const hours = page.getByRole("list", { name: "Person" });
  return { page, server, hours };
}

test.describe("what's usual in front of a camera @medium @mobile", () => {
  test("is shown for each hour of the day", async ({ frigateApp }) => {
    const { page, hours } = await open(frigateApp, "front_door");
    await expect(page.getByText("Known for 27 days")).toBeVisible();
    const items = hours.getByRole("listitem");
    await expect(items).toHaveCount(24);
    await expect(items.first()).toHaveText("00:30 to 01:30: on 0 of 27 days");
    await expect(items.nth(11)).toHaveText("11:30 to 12:30: on 27 of 27 days");
    await expect(items.nth(23)).toHaveText("23:30 to 00:30: on 0 of 27 days");
    await expect(page.getByText("Called normal")).toHaveCount(0);

    // for all who don't use a screen reader, it's below
    const reading = page.getByText("12:30 to 13:30: on 27 of 27 days");
    await expect(reading.filter({ visible: true })).toHaveCount(1);
    await hours.scrollIntoViewIfNeeded();
    const box = (await items.nth(12).boundingBox())!;
    const [x, y] = [box.x + box.width / 2, box.y + box.height / 2];

    if (frigateApp.isMobile) {
      await page.touchscreen.tap(x, y);
    } else {
      await page.mouse.move(x, y);
    }

    await expect(reading.filter({ visible: true })).toHaveCount(2);
  });

  test("isn't known yet when a camera is new", async ({ frigateApp }) => {
    const habits = someHabits();
    habits.backyard.ready = false;
    const { page, hours } = await open(frigateApp, "backyard", habits);
    await expect(page.getByText("Reading what was saved")).toBeVisible();
    await expect(hours).toHaveCount(0);

    // it asks again on its own
    habits.backyard.ready = true;
    await expect(page.getByText("Learning, 3 of 7 days")).toBeVisible({
      timeout: 15_000,
    });
    await expect(hours).toBeVisible();
  });

  test("isn't shown if that camera points nothing out", async ({
    frigateApp,
  }) => {
    const habits = someHabits();
    habits.garage.objects = { person: habitBetween(0, 24) };
    const { page } = await open(frigateApp, "garage", habits);
    await expect(page.getByText("On how many days")).toHaveCount(0);
    await expect(page.getByRole("button", { name: "Learn anew" })).toHaveCount(
      0,
    );
  });

  test("can be learned anew, once that's confirmed", async ({ frigateApp }) => {
    const { page, server } = await open(frigateApp, "front_door");
    const start = page.getByRole("button", { name: "Learn anew", exact: true });
    const dialog = page.getByRole("alertdialog", {
      name: "Forget what's usual for Front Door?",
    });
    await start.click();
    await expect(dialog).toContainText("For the next 7 days, Frigate only");
    await dialog.getByRole("button", { name: "Cancel" }).click();
    await expect(dialog).toHaveCount(0);
    expect(server.changes).toEqual([]);

    await start.click();
    await dialog.getByRole("button", { name: "Forget and learn anew" }).click();
    await expect(page.getByText("Learning, 0 of 7 days")).toBeVisible();
    expect(server.changes).toEqual(["DELETE front_door"]);
  });

  test("comes with what somebody has called normal", async ({ frigateApp }) => {
    const habits = someHabits();
    habits.front_door.objects.person.accepted = Array.from(
      { length: 6 },
      (_, i) => ({
        id: `visit-${i}`,
        reason: i ? "time" : "place",
        until: Date.UTC(2026, 6, 14 + i, 12) / 1000,
      }),
    );
    const { page, server } = await open(frigateApp, "front_door", habits);
    const list = page.getByRole("listitem").filter({
      has: page.getByRole("button", { name: "Undo" }),
    });
    await expect(list).toHaveCount(4);
    // the latest first
    await expect(list.first()).toContainText("Person · Unusual time");
    await expect(list.first()).toContainText("until Jul 19");
    await page.getByRole("button", { name: "Show all 6" }).click();
    await expect(list).toHaveCount(6);
    await expect(list.last()).toContainText("Unusual place");
    await expect(list.last().getByRole("link")).toHaveAttribute(
      "href",
      /\/explore\?event_id=visit-0$/,
    );

    await list.last().getByRole("button", { name: "Undo" }).click();
    await expect(list).toHaveCount(5);
    expect(server.changes).toEqual(["DELETE visit-0"]);

    server.refusal = "The disk is full";
    await list.last().getByRole("button", { name: "Undo" }).click();
    await expect(page.getByText(/saved: The disk is full/)).toBeVisible();
    await expect(list).toHaveCount(5);
  });

  test("is summed up for all cameras", async ({ frigateApp }) => {
    const { page } = await open(frigateApp, null);
    await expect(
      page.getByText(
        "Knows what's usual in front of 1 camera. Still learns it for 1 camera.",
      ),
    ).toBeVisible();
  });
});

test.describe("notifications only about what's unusual @medium @mobile", () => {
  for (const isKnown of [false, true]) {
    test(`${isKnown ? "work" : "need"} what's usual`, async ({
      frigateApp,
    }) => {
      const { page } = frigateApp;
      const camera = {
        notifications: { only_unusual: true },
        review: { unusual: { enabled: isKnown } },
      };
      await frigateApp.installDefaults({
        configSchema: CONFIG_SCHEMA,
        config: { cameras: { front_door: camera } },
      });
      await frigateApp.goto(
        "/settings?page=cameraNotifications&camera=front_door",
      );
      await expect(
        page.getByRole("switch", { name: "Only what's unusual" }),
      ).toBeChecked();
      const warning = page.getByText("This has no effect while");
      await expect(warning).toHaveCount(isKnown ? 0 : 1);
    });
  }
});

test.describe("the hours of a day @medium", () => {
  const habit = habitBetween(6, 18);
  const starts = (offset: number) =>
    hoursOfDay(habit, offset).map(({ start }) => start / 60);

  test("start at midnight, or as soon after that as in UTC", () => {
    expect(starts(0)[0]).toBe(0);
    expect(starts(-300)[0]).toBe(0);
    expect(starts(330)).toEqual(Array.from({ length: 24 }, (_, i) => i + 0.5));
    expect(starts(-210)[0]).toBe(0.5);
    expect(starts(345)[0]).toBe(0.75);

    // in New York in winter
    const [first] = hoursOfDay(habit, -300);
    expect(first).toEqual({ ...{ utc: 5, start: 0 }, watched: 27, seen: 0 });
    expect(hoursOfDay(habit, -300)[1].seen).toBe(27);
  });

  test("differ in how usual something is", () => {
    const levels = [0, 1, 7, 14, 21, 27].map((seen) =>
      levelOf({ watched: 28, seen }),
    );
    expect(levels).toEqual([0, 1, 1, 2, 3, 4]);
    expect(levelOf({ watched: 0, seen: 0 })).toBeNull();
    expect(daysKnown(habit)).toBe(27);
    expect(daysKnown(habitBetween(0, 0, 0))).toBe(0);
  });
});
