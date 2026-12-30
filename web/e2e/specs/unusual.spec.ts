/**
 * What stands out in front of a camera, as it hardly ever happens there: where the web
 * app points that out, how it explains it, and what happens when somebody says that it's
 * normal.
 */
import { tickOffWatched } from "../helpers/reviewed";
import type { Locator, Page } from "@playwright/test";
import { test, expect, type FrigateApp } from "../fixtures/frigate-test";
import type { ApiMockOverrides } from "../helpers/api-mocker";
import { viewerProfile } from "../fixtures/mock-data/profile";
import { RecordedWalk, START } from "../helpers/recording";
import { HabitServer, someHabits, strangerAt } from "../helpers/unusual";
import {
  isWanted,
  reasonOf,
  type UnusualObject,
  unusualOf,
} from "../../src/lib/unusual";
import type { ReviewSegment } from "../../src/types/review";

const NOW = Date.now() / 1000;
const NEVER_AT_THAT_TIME =
  "There was no other here around this time on the 27 days before.";

/** Something on the review page that took place so many minutes ago. */
function item(
  id: string,
  minutes: number,
  { data, ...changes }: Partial<ReviewSegment> = {},
): ReviewSegment {
  const start_time = NOW - minutes * 60;

  return {
    ...{ id, camera: "front_door", severity: "alert", start_time },
    end_time: start_time + 20,
    thumb_path: `/clips/${id}.webp`,
    has_been_reviewed: false,
    ...changes,
    data: {
      ...{ audio: [], detections: [`${id}-object`], objects: ["person"] },
      ...{ sub_labels: [], significant_motion_areas: [], zones: [] },
      ...data,
    },
  };
}

const STRANGER = strangerAt(NOW - 600, "stranger");
const BEAR: UnusualObject = {
  ...{ id: "bear", label: "bear", reason: "kind", time: NOW - 1200 },
  ...{ days: 25, seen: 1 },
};
const ORDINARY = item("ordinary", 5);
const AT_NIGHT = item("at-night", 10, {
  data: { unusual: [STRANGER] } as never,
});
const VISIT = item("visit", 20, {
  ...{ camera: "backyard", severity: "detection" },
  data: { objects: ["bear"], unusual: [BEAR] } as never,
});

class ReviewPage {
  readonly tabs: Locator;
  readonly unusualTab: Locator;
  readonly items: Locator;

  constructor(readonly page: Page) {
    this.tabs = page.getByRole("radio");
    this.unusualTab = page.getByRole("radio", { name: "Unusual" });
    this.items = page.locator(".review-item");
  }
}

type Setup = ApiMockOverrides & {
  server?: HabitServer;
  /** How many there are in all. */
  summary?: { total_alert: number; total_detection: number };
};

async function openReview(
  app: FrigateApp,
  {
    reviews = [ORDINARY, AT_NIGHT, VISIT],
    server = new HabitServer(),
    summary,
    ...overrides
  }: Setup = {},
) {
  await app.installDefaults({ reviews, ...overrides });
  await server.install(app.page);

  if (summary) {
    const last24Hours = {
      ...{ reviewed_alert: 0, reviewed_detection: 0 },
      ...summary,
    };
    await app.page.route(/\/api\/review\/summary/, (route) =>
      route.fulfill({ json: { last24Hours } }),
    );
  }

  await app.goto("/review");
  return new ReviewPage(app.page);
}

test.describe("What's unusual on the review page @high @mobile", () => {
  test("has a tab of its own, whatever the severity", async ({
    frigateApp,
  }) => {
    const review = await openReview(frigateApp);
    // among all others, it has a mark
    await expect(review.items).toHaveCount(2);
    await expect(review.items.nth(0)).not.toContainText("Unusual");
    await expect(review.items.nth(1)).toContainText("Unusual time");

    await expect(review.unusualTab).toContainText("2");
    await review.unusualTab.click();
    await expect(review.items).toHaveCount(2);
    await expect(review.items.nth(0)).toContainText("Unusual time");
    await expect(review.items.nth(1)).toContainText("Rarely here");
  });

  test("explains itself when it's pointed at", async ({ frigateApp }) => {
    test.skip(frigateApp.isMobile, "a tap shows the recording and explains it");
    const review = await openReview(frigateApp);
    await review.unusualTab.click();
    const tooltip = review.page.getByRole("tooltip");
    await expect(tooltip).toHaveCount(0);

    await review.items.nth(0).getByText("Unusual time").hover();
    await expect(tooltip).toContainText("Person · Unusual time");
    await expect(tooltip).toContainText(NEVER_AT_THAT_TIME);

    // on the way to the next one, it's gone
    await review.page.mouse.move(700, 700, { steps: 5 });
    await expect(tooltip).toHaveCount(0);
    await review.items.nth(1).getByText("Rarely here").hover();
    await expect(tooltip).toContainText("Bear · Rarely here");
    await expect(tooltip).toContainText(
      "There was another here on only one of the 25 days before.",
    );
  });

  test("takes no room if there's nothing to review", async ({ frigateApp }) => {
    const server = new HabitServer(someHabits(), [STRANGER]);
    // somebody has called that normal, and the other one is done
    server.accept("stranger");
    const reviews = [ORDINARY, AT_NIGHT, { ...VISIT, has_been_reviewed: true }];
    await tickOffWatched(frigateApp);
    const review = await openReview(frigateApp, { server, reviews });
    await expect(review.items).toHaveCount(2);
    await expect(review.items.nth(1)).not.toContainText("Unusual");
    await expect(review.tabs).toHaveCount(3);

    await review.page
      .getByRole(frigateApp.isMobile ? "button" : "switch", {
        name: "Show Reviewed",
      })
      .click();
    await expect(review.unusualTab).toContainText("1");
  });

  test("shows up as soon as the server has noticed it", async ({
    frigateApp,
  }) => {
    const before = { ...AT_NIGHT, end_time: undefined, data: ORDINARY.data };
    const review = await openReview(frigateApp, { reviews: [before] });
    await expect(review.items).toHaveCount(1);
    await expect(review.tabs).toHaveCount(3);

    const after = { ...before, data: AT_NIGHT.data };
    frigateApp.ws.sendReview({ type: "update", before, after });
    await expect(review.unusualTab).toContainText("1");
    await expect(review.items).toContainText("Unusual time");

    // one that the page hasn't loaded yet
    const news = { ...VISIT, id: "news", severity: "alert" };
    frigateApp.ws.sendReview({ type: "new", before: news, after: news });
    await expect(review.unusualTab).toContainText("2");
  });

  test("can be marked as reviewed without the rest", async ({ frigateApp }) => {
    const reviews = [ORDINARY, AT_NIGHT, VISIT];
    const front_door = { record: { enabled_in_config: true } };
    await tickOffWatched(frigateApp);
    const review = await openReview(frigateApp, {
      reviews,
      config: { cameras: { front_door } },
    });
    await review.page.route("**/api/reviews/viewed", (route) => {
      const { ids } = route.request().postDataJSON();
      expect(ids).toEqual(["at-night", "visit"]);
      const isIn = ({ id }: ReviewSegment) => ids.includes(id);
      reviews.splice(
        ...[0, 3],
        ...reviews.map((one) => ({ ...one, has_been_reviewed: isIn(one) })),
      );
      return route.fulfill({ json: { success: true } });
    });
    await review.unusualTab.click();
    await expect(review.items).toHaveCount(2);

    await review.page
      .getByRole("button", { name: "Mark these items as reviewed" })
      .click();
    await expect(review.page.getByText("nothing unusual to")).toBeVisible();
    // it stays there until somebody leaves it
    await review.tabs.first().click();
    await expect(review.items).toHaveCount(1);
    await expect(review.tabs).toHaveCount(3);
  });

  for (const language of ["en", "de"]) {
    test(`leaves room for everything else, in "${language}"`, async ({
      frigateApp,
    }) => {
      const { page, isMobile } = frigateApp;
      await page.addInitScript((language) => {
        localStorage.setItem("frigate-ui-language", language);
      }, language);
      const reviews = Array.from({ length: 120 }, (_, i) => ({
        ...AT_NIGHT,
        id: `${i}`,
        severity: i % 2 ? "alert" : "detection",
      }));
      const { tabs } = await openReview(frigateApp, {
        reviews,
        summary: { total_alert: 188, total_detection: 1640 },
      });
      await expect(tabs).toHaveCount(4);
      const header = tabs.first().locator("../..");
      const widths = isMobile
        ? [320, 360, 390, 430, 600, 767]
        : [768, 820, 960, 1024, 1180, 1440, 1920];

      for (const width of widths) {
        await page.setViewportSize({ width, height: 800 });
        await expect
          .poll(() => header.evaluate(problemOf), { message: `${width} px` })
          .toBeNull();
      }
    });
  }
});

/** Say what doesn't fit into a bar with tabs at its left side. */
function problemOf(bar: Element): string | null {
  const tabs = [...bar.querySelectorAll("[role=radio]")];
  const right = (element: Element) => element.getBoundingClientRect().right;
  const others = [...bar.lastElementChild!.children]
    .map((element) => element.getBoundingClientRect())
    .filter(({ width }) => width > 0);

  if (tabs.some((tab) => tab.scrollHeight > tab.clientHeight + 2)) {
    return "a tab wraps";
  }

  if (others[0].left < right(tabs.at(-1)!) + 7) {
    return "the tabs and the buttons touch each other";
  }

  return others.at(-1)!.right > window.innerWidth - 7
    ? "the last button leaves the screen"
    : null;
}

test.describe("Why something is unusual @high @mobile", () => {
  /** Follow the mark of a review item to its recording. */
  async function openDetails(app: FrigateApp, isViewer = false) {
    const id = "1700000000.5-walker";
    const server = new HabitServer(someHabits(), [strangerAt(START + 3, id)]);
    const review = item("walk", 0, {
      ...{ start_time: START, end_time: START + 40 },
      data: { detections: [id], unusual: [strangerAt(START + 3, id)] } as never,
    });
    const { label, ...unusual } = strangerAt(START + 3);
    const event = {
      ...{ id, label, camera: "front_door", zones: [], has_clip: true },
      ...{ start_time: START, end_time: START + 40, has_snapshot: true },
      data: { type: "object", score: 0.8, top_score: 0.8, path_data: [] },
    };
    Object.assign(event.data, { unusual, box: [0.1, 0.2, 0.1, 0.4] });

    const { page } = app;
    await app.installDefaults({
      reviews: [review],
      config: { cameras: { front_door: { record: { enabled: true } } } },
      profile: isViewer ? viewerProfile() : undefined,
    });
    await server.install(page);
    await new RecordedWalk(app).install(app);
    await page.route("**/api/event_ids**", (route) =>
      route.fulfill({ json: [event] }),
    );
    await page.route("**/api/timeline**", (route) =>
      route.fulfill({ json: [] }),
    );
    await app.goto("/review");
    await page.locator(".review-item").getByText("Unusual time").click();
    return { page, server, id };
  }

  test("is told next to the recording, and can be called normal", async ({
    frigateApp,
  }) => {
    const { page, server, id } = await openDetails(frigateApp);
    const why = page.getByText(NEVER_AT_THAT_TIME);
    await expect(why).toBeVisible({ timeout: 15_000 });

    await page.getByRole("button", { name: "That's normal here" }).click();
    await expect(page.getByText("Called normal")).toBeVisible();
    await expect(
      page.getByText("Others like it won't stand out until Jul 14."),
    ).toBeVisible();
    await expect(page.getByText("Unusual time")).toHaveCount(0);

    await page.getByRole("button", { name: "Undo" }).click();
    await expect(why).toBeVisible();
    expect(server.changes).toEqual([`POST ${id}`, `DELETE ${id}`]);

    server.refusal = "There's no such object anymore";
    await page.getByRole("button", { name: "That's normal here" }).click();
    await expect(
      page.getByText(/couldn't be saved.*no such object/),
    ).toBeVisible();
    await expect(why).toBeVisible();
  });

  test("is told to viewers, too, but they can't change it", async ({
    frigateApp,
  }) => {
    const { page } = await openDetails(frigateApp, true);
    await expect(page.getByText(NEVER_AT_THAT_TIME)).toBeVisible({
      timeout: 15_000,
    });
    await expect(
      page.getByRole("button", { name: "That's normal here" }),
    ).toHaveCount(0);
  });
});

test.describe("What's unusual in Explore @high @mobile", () => {
  const event = (id: string, unusual: object | null) => ({
    ...{ id, label: "person", camera: "front_door", zones: [] },
    ...{ has_clip: true, has_snapshot: true, start_time: NOW - 600 },
    end_time: NOW - 580,
    data: {
      ...{ type: "object", score: 0.8, top_score: 0.8, path_data: [] },
      ...{ box: [0.1, 0.2, 0.1, 0.4], region: [0, 0, 1, 1], unusual },
    },
  });
  const events = [event("stranger", STRANGER), event("ordinary", null)];

  test("has a mark, and its details say why", async ({ frigateApp }) => {
    const { page } = frigateApp;
    await frigateApp.installDefaults({
      events,
      profile: frigateApp.isMobile ? viewerProfile() : undefined,
    });
    await new HabitServer(someHabits(), [STRANGER]).install(page);
    await frigateApp.goto("/explore?labels=person");
    const mark = page.getByRole("img", { name: "Unusual time" });
    await expect(mark).toHaveCount(1);

    await page.locator("img[src*='stranger/thumbnail']").first().click();
    await expect(page.getByText(NEVER_AT_THAT_TIME)).toBeVisible();
    const call = page.getByRole("button", { name: "That's normal here" });

    if (frigateApp.isMobile) {
      await expect(call).toHaveCount(0);
    } else {
      await call.click();
      await expect(page.getByText("Called normal")).toBeVisible();
      await expect(mark).toHaveCount(0);
    }
  });

  test("can be all that's shown", async ({ frigateApp }) => {
    const { page } = frigateApp;
    await frigateApp.installDefaults({ events });
    await new HabitServer().install(page);
    await frigateApp.goto("/explore?labels=person");
    await page.getByLabel("More Filters").first().click();
    const onlyUnusual = page.getByRole("switch", {
      name: "Only what's unusual",
    });
    await expect(onlyUnusual).not.toBeChecked();
    await onlyUnusual.click();

    const request = page.waitForRequest(/\/api\/events\?.*unusual=1/);
    await page.getByRole("button", { name: "Apply" }).click();
    await request;
    await expect(page).toHaveURL(/unusual=1/);

    await page.getByLabel("More Filters").first().click();
    await expect(onlyUnusual).toBeChecked();
    await page.getByRole("button", { name: "Reset" }).click();
    await expect(onlyUnusual).not.toBeChecked();
    await page.getByRole("button", { name: "Apply" }).click();
    await expect(page).not.toHaveURL(/unusual/);
  });

  test("isn't offered if no camera points it out", async ({ frigateApp }) => {
    const { page } = frigateApp;
    const habits = someHabits();

    for (const camera of Object.values(habits)) {
      camera.enabled = false;
    }

    await frigateApp.installDefaults({ events, habits });
    await frigateApp.goto("/explore?labels=person");
    await page.getByLabel("More Filters").first().click();
    await expect(page.getByText("Sub Labels").first()).toBeVisible();
    await expect(
      page.getByRole("switch", { name: "Only what's unusual" }),
    ).toHaveCount(0);
  });

  test("can be asked for in the search box", async ({ frigateApp }) => {
    const { page } = frigateApp;
    await frigateApp.installDefaults({
      events,
      config: { semantic_search: { enabled: true, model: "genai" } },
    });
    await new HabitServer().install(page);
    await frigateApp.goto("/explore");
    const search = page.locator("input").first();
    await search.fill("unusual:yes");
    await search.press("Enter");
    await expect(page).toHaveURL(/unusual=1/);
    await expect(page.getByText("Unusual: Yes")).toBeVisible();
  });
});

test.describe("What's unusual right now @high @mobile", () => {
  test("has a mark on the live pictures", async ({ frigateApp }) => {
    const { page, ws } = frigateApp;
    await new HabitServer().install(page);
    await frigateApp.goto("/");
    const camera = page.locator("[data-camera='front_door']");
    const mark = camera.getByRole("img", { name: "Unusual time" });
    let area = 5000;
    const see = (type: string, unusual: object | null) => {
      const after = {
        ...{ id: "stranger", camera: "front_door", label: "person" },
        ...{ sub_label: null, stationary: false, start_time: NOW, unusual },
        // it always comes closer
        ...{ area: area++, ratio: 0.5, score: 0.8 },
      };
      ws.sendEvent({ type, before: after, after });
    };
    // it only listens a moment after that
    await expect(async () => {
      see("update", null);
      await expect(camera.locator(".bg-gray-500 svg")).toBeVisible({
        timeout: 500,
      });
    }).toPass();
    await expect(mark).toHaveCount(0);

    see("update", strangerAt(NOW));
    await expect(mark).toBeVisible();
    see("end", strangerAt(NOW));
    await expect(mark).toHaveCount(0);
  });
});

test.describe("What stands out @high", () => {
  const all: UnusualObject[] = [
    { ...STRANGER, id: "1", reason: "stay" },
    { ...STRANGER, id: "2", reason: "place" },
    { ...STRANGER, id: "3", reason: "kind" },
  ];
  const ids = (objects: UnusualObject[]) => objects.map(({ id }) => id);

  test("comes with the clearest reason first", () => {
    expect(ids(unusualOf(all, new Set()))).toEqual(["3", "2", "1"]);
    expect(ids(unusualOf(all, new Set(["3"])))).toEqual(["2", "1"]);
    // what's normal isn't known yet
    expect(unusualOf(all, undefined)).toEqual([]);

    expect(reasonOf([{ unusual: "stay" }, { unusual: "time" }])).toBe("time");
    expect(reasonOf([{ unusual: null }])).toBeUndefined();
  });

  test("only counts if the page shows such items", () => {
    const review = item("a", 1, {
      data: { ...ORDINARY.data, objects: ["person-verified"], zones: ["way"] },
    });
    expect(isWanted(review, {})).toBe(true);
    expect(isWanted(review, { cameras: ["backyard"] })).toBe(false);
    expect(isWanted(review, { labels: ["person"] })).toBe(true);
    expect(isWanted(review, { labels: ["car"] })).toBe(false);
    expect(isWanted(review, { zones: ["porch"] })).toBe(false);
    // that's a day in the past
    expect(isWanted(review, { after: NOW - 9000 })).toBe(false);
  });
});
