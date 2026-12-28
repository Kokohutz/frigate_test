/**
 * Where the link in a message leads -- MEDIUM tier.
 *
 * People open it seconds or days later, and Frigate decides only then what shows them
 * the most: live video, the recording, or what's left of the object.
 */
import type { Page } from "@playwright/test";
import { test, expect } from "../fixtures/frigate-test";
import { BASE_CONFIG } from "../fixtures/mock-data/config";
import { restrictedProfile } from "../fixtures/mock-data/profile";
import { MessageServer, NOW, openMessages } from "../helpers/messages";
import { getMomentPage, readMoment } from "../../src/lib/messages/moment";

const HOUR = 3600;

const linkTo = (camera: string, time: number) =>
  `/moment?${new URLSearchParams({ camera, time: `${time}`, id: "1.5-abc" })}`;

/** Every address that the page has had, also the ones that it only passes through. */
function follow(page: Page): string[] {
  const seen: string[] = [];
  page.on("framenavigated", (frame) => {
    const { pathname, search, hash } = new URL(frame.url());
    seen.push(`${pathname}${search}${hash}`);
  });
  return seen;
}

test.describe("The link in a message @medium @mobile", () => {
  test("leads to live video if it has just happened", async ({
    frigateApp,
  }) => {
    const { page } = await openMessages(frigateApp, new MessageServer(), {
      path: linkTo("front_door", NOW - 20),
    });
    await expect(page).toHaveURL(/\/#front_door$/);
  });

  test("leads to the recording from right before it", async ({
    frigateApp,
  }) => {
    const seen = follow(frigateApp.page);
    const { page } = await openMessages(frigateApp, new MessageServer(), {
      path: linkTo("front_door", NOW - HOUR + 0.7),
    });
    await expect(page).toHaveURL(/\/review$/);
    expect(seen).toContain(`/review?timestamp=front_door_${NOW - HOUR - 5}`);
    await expect(page.getByText("10:59:55").first()).toBeVisible();

    // that page isn't a stop on the way back
    await page.goBack();
    await expect(page).not.toHaveURL(/\/moment/);
  });

  test("leads to what's saved of it if there's no recording", async ({
    frigateApp,
  }) => {
    const seen = follow(frigateApp.page);
    const server = new MessageServer(undefined, {
      cameras: { backyard: { record: { enabled: false } } },
    });
    const { page } = await openMessages(frigateApp, server, {
      path: linkTo("backyard", NOW - HOUR),
    });
    await expect(page).toHaveURL(/\/explore/);
    expect(seen).toContain("/explore?event_id=1.5-abc");
  });

  for (const [when, time] of [
    ["now", NOW - 20],
    ["then", NOW - HOUR],
  ] as const) {
    test(`tells if they can't see what's there ${when}`, async ({
      frigateApp,
    }) => {
      const roles = { family: ["garage"] } as object;
      const server = new MessageServer({}, { auth: { roles } });
      const { page } = await openMessages(frigateApp, server, {
        path: linkTo("backyard", time),
        profile: restrictedProfile(["garage"], { role: "family" }),
      });
      await expect(
        page.getByText(/unknown or unauthorized camera/),
      ).toBeVisible();
      await expect(page).toHaveURL(/\/review$/);
    });
  }

  test("leads to the review page if it can't be read", async ({
    frigateApp,
  }) => {
    const { page } = await openMessages(frigateApp, new MessageServer(), {
      path: "/moment?camera=front_door",
    });
    await expect(page).toHaveURL(/\/review$/);
  });

  test("is read like it's written", () => {
    const read = (query: string) => readMoment(new URLSearchParams(query));
    expect(read("camera=a&time=100.5&id=1.5-abc")).toEqual({
      ...{ camera: "a", time: 100.5, objectId: "1.5-abc" },
    });
    // like a problem with a camera
    expect(read("camera=a&time=100")?.objectId).toBeNull();
    expect(read("camera=a&time=soon")).toBeNull();
    expect(read("time=100")).toBeNull();

    const moment = { camera: "a b", time: 1000.9, objectId: null };
    const { record } = BASE_CONFIG.cameras.front_door;
    const recorded = { record: { ...record, enabled: true } } as never;
    expect(getMomentPage(moment, recorded, 1060)).toBe("/#a%20b");
    const recording = "/review?timestamp=a+b_995";
    expect(getMomentPage(moment, recorded, 1061)).toBe(recording);
    // there's nothing else to show
    const watched = { record: { ...record, enabled: false } } as never;
    expect(getMomentPage(moment, watched, 1061)).toBe(recording);
  });
});
