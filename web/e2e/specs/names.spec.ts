/**
 * Telling who somebody is: next to the recording, for several at once in the paths, and
 * where the names show up then.
 */
import type { Page, Route } from "@playwright/test";
import { test, expect, type FrigateApp } from "../fixtures/frigate-test";
import { viewerProfile } from "../fixtures/mock-data/profile";
import { HOME, openPaths, walk } from "../helpers/paths";
import { RecordedWalk, START } from "../helpers/recording";
import { withNamedObjects, withNamedReviews } from "../../src/lib/names";
import { countNames, nameKeyOf } from "../../src/lib/paths/names";

type Given = { ids: string[]; name: string };

/** Stands in for the part of the server that knows the names. */
class NameServer {
  readonly given: Given[] = [];
  isBroken = false;

  constructor(private readonly known: string[] = []) {}

  async install(page: Page) {
    await page.route(/\/api\/names(\?|$)/, (route) => this.answer(route));
  }

  private async answer(route: Route) {
    if (route.request().method() === "GET") {
      await route.fulfill({
        json: this.known.map((name, i) => ({
          ...{ name, count: 3, last_id: `last-${i}`, camera: "front_door" },
          last_seen: START - i * 3600,
        })),
      });
    } else if (this.isBroken) {
      await route.fulfill({ status: 500, json: { success: false } });
    } else {
      this.given.push(route.request().postDataJSON() as Given);
      await route.fulfill({ json: { success: true, count: 1 } });
    }
  }
}

/** Nothing in it may leave the screen. */
async function expectToFit(page: Page) {
  expect(
    await page.getByRole("dialog").evaluate((dialog) =>
      [dialog, ...dialog.querySelectorAll("button, input, img")].every(
        (part) => {
          const { left, right } = part.getBoundingClientRect();
          return left >= 0 && right <= window.innerWidth;
        },
      ),
    ),
  ).toBe(true);
}

test.describe("Who is this, next to a recording @high @mobile", () => {
  async function openDetails(app: FrigateApp, isViewer = false) {
    const id = "1700000000.5-walker";
    const server = new NameServer(["Nina", "Sam"]);
    const { page } = app;
    await app.installDefaults({
      reviews: [
        {
          ...{ id: "walk", camera: "front_door", severity: "alert" },
          ...{ start_time: START, end_time: START + 40 },
          ...{ has_been_reviewed: false, thumb_path: "/clips/walk.webp" },
          data: {
            ...{ audio: [], detections: [id], objects: ["person"] },
            ...{ sub_labels: [], significant_motion_areas: [], zones: [] },
          },
        },
      ] as never,
      config: { cameras: { front_door: { record: { enabled: true } } } },
      profile: isViewer ? viewerProfile() : undefined,
    });
    await server.install(page);
    await new RecordedWalk(app).install(app);
    await page.route("**/api/event_ids**", (route) =>
      route.fulfill({
        json: [
          {
            ...{ id, label: "person", sub_label: null, camera: "front_door" },
            ...{ zones: [], has_clip: true, has_snapshot: true },
            ...{ start_time: START, end_time: START + 40 },
            data: {
              ...{ type: "object", score: 0.8, top_score: 0.8 },
              ...{ path_data: [], box: [0.1, 0.2, 0.1, 0.4] },
            },
          },
        ],
      }),
    );
    await page.route("**/api/timeline**", (route) =>
      route.fulfill({ json: [] }),
    );
    await app.goto("/review");
    await page.locator(".review-item").first().click();

    if (app.isMobile) {
      await page.getByRole("button", { name: /select timeline/i }).click();
      await page.getByText("Detail", { exact: true }).click();
    } else {
      await page.getByRole("radio", { name: "Detail" }).click();
    }

    return { page, server, id };
  }

  test("can be somebody new, corrected, and taken back", async ({
    frigateApp,
  }) => {
    const { page, server, id } = await openDetails(frigateApp);
    const ask = page.getByRole("button", { name: "Who is this?" });
    await expect(ask).toBeVisible({ timeout: 15_000 });
    await ask.click();
    await expectToFit(page);
    const save = page.getByRole("button", { name: "Save", exact: true });
    await expect(save).toBeDisabled();

    // what's typed is also looked for among the names so far
    const known = page.getByRole("list", { name: "Names so far" });
    await expect(known.getByRole("listitem")).toHaveCount(2);
    await page.getByLabel("New name").fill("  Robin ");
    await expect(known).toHaveCount(0);
    server.isBroken = true;
    await save.click();
    await expect(page.getByText("The name couldn't be saved")).toBeVisible();
    server.isBroken = false;
    await save.click();
    await expect(page.getByText("Saved: Robin")).toBeVisible();
    await expect(ask).toHaveCount(0);
    const change = page.getByRole("button", { name: "Change the name" });
    await expect(change).toBeVisible();

    // somebody who's known already
    await change.click();
    await expect(page.getByText("Now: Robin")).toBeVisible();
    await page.getByLabel("New name").fill("sa");
    await known.getByRole("button", { name: /^Sam/ }).click();
    await expect(page.getByText("Saved: Sam")).toBeVisible();

    await change.click();
    await page.getByRole("button", { name: "Take the name away" }).click();
    await expect(ask).toBeVisible();
    expect(server.given).toEqual([
      { ids: [id], name: "Robin" },
      { ids: [id], name: "Sam" },
      { ids: [id], name: "" },
    ]);
  });

  test("doesn't make two out of the same name", async ({ frigateApp }) => {
    const { page, server, id } = await openDetails(frigateApp);
    await page
      .getByRole("button", { name: "Who is this?" })
      .click({ timeout: 15_000 });
    await expect(page.getByRole("listitem").getByText("Nina")).toBeVisible();
    await page.getByLabel("New name").fill("nina");
    await page.keyboard.press("Enter");
    await expect(page.getByText("Saved: Nina")).toBeVisible();
    expect(server.given).toEqual([{ ids: [id], name: "Nina" }]);
  });

  test("isn't asked of viewers", async ({ frigateApp }) => {
    const { page } = await openDetails(frigateApp, true);
    await expect(page.getByText("Person").first()).toBeVisible({
      timeout: 15_000,
    });
    await expect(
      page.getByRole("button", { name: "Who is this?" }),
    ).toHaveCount(0);
  });
});

test.describe("Names in the review @high @mobile", () => {
  test("are on the pictures", async ({ frigateApp }) => {
    const { page } = frigateApp;
    const item = (id: string, sub_labels: string[]) => ({
      ...{ id, camera: "front_door", severity: "alert", start_time: START },
      ...{ end_time: START + 40, has_been_reviewed: false },
      thumb_path: `/clips/${id}.webp`,
      data: {
        ...{ audio: [], detections: [id], objects: ["person-verified"] },
        ...{ sub_labels, significant_motion_areas: [], zones: [] },
      },
    });
    await frigateApp.installDefaults({
      reviews: [
        item("both", ["Sam", "Nina"]),
        item("logo", ["amazon"]),
      ] as never,
    });
    await frigateApp.goto("/review");
    const cards = page.locator(".review-item");
    await expect(cards).toHaveCount(2);
    await expect(cards.getByText("Sam, Nina")).toBeVisible();
    // a parcel service isn't somebody's name
    await expect(cards.getByText(/amazon/i)).toHaveCount(0);
  });
});

test.describe("Who went where @high @mobile", () => {
  const MORE = [
    ...HOME,
    walk("again", { hour: 19, from: [0.1, 0.3], to: [0.9, 0.3] }),
  ];

  test("can be told for several at once, and looked at one by one", async ({
    frigateApp,
  }) => {
    const server = new NameServer(["Sam"]);
    const paths = await openPaths(frigateApp, { objects: MORE });
    const { page } = paths;
    await server.install(page);
    await expect(paths.rows).toHaveCount(5);
    const people = page
      .getByRole("group", { name: "Show only somebody" })
      .getByRole("button");
    await expect(people).toHaveText([/Sam.*1/, /No name yet.*2/]);

    await people.filter({ hasText: "No name yet" }).click();
    await expect(paths.rows).toHaveCount(2);
    await page.getByRole("button", { name: "Name several" }).click();
    await expect(
      page.getByText("Tap everybody who is the same person."),
    ).toBeVisible();
    await paths.rows.first().click();
    await expect(page.getByText("1 chosen")).toBeVisible();
    await expect(paths.rows.first()).toHaveAttribute("aria-pressed", "true");
    await paths.rows.first().click();
    await page.getByRole("button", { name: "All 2" }).click();
    await expect(page.getByText("2 chosen")).toBeVisible();

    await page.getByRole("button", { name: "Who is this?" }).click();
    await expect(page.getByText("All 2 get this name.")).toBeVisible();
    await expectToFit(page);
    await page.getByRole("listitem").getByText("Sam").click();
    await expect(page.getByText("Saved: Sam, 2 times")).toBeVisible();
    expect(server.given).toHaveLength(1);
    expect(server.given[0].name).toBe("Sam");
    expect(server.given[0].ids.sort()).toEqual(["again", "stranger"]);
    await expect(paths.rows).toHaveCount(0);

    // now all of them are Sam's
    await people.filter({ hasText: "No name yet" }).click();
    await people.filter({ hasText: "Sam" }).click();
    await expect(paths.rows).toHaveCount(3);
    await expect(paths.rows).toHaveText([/^Sam/, /^Sam/, /^Sam/]);
    expect(paths.address.get("names")).toContain("Sam");
    await page.reload();
    await expect(paths.rows).toHaveCount(1);
  });

  test("can be told while watching", async ({ frigateApp }) => {
    const server = new NameServer();
    const paths = await openPaths(frigateApp, { objects: MORE });
    const { page } = paths;
    await server.install(page);
    await paths.rows.first().click();
    await page.getByRole("button", { name: "Who is this?" }).click();
    await page.getByLabel("New name").fill("Nina");
    await page.getByRole("button", { name: "Save", exact: true }).click();
    await expect(paths.rows.first()).toContainText("Nina");
    expect(server.given).toEqual([{ ids: ["again"], name: "Nina" }]);
  });

  test("can be looked at by viewers, but not changed", async ({
    frigateApp,
  }) => {
    const paths = await openPaths(frigateApp, {
      objects: MORE,
      profile: viewerProfile(),
    });
    const { page } = paths;
    await expect(paths.rows).toHaveCount(5);
    await expect(
      page.getByRole("button", { name: "Name several" }),
    ).toHaveCount(0);
    await paths.rows.first().click();
    await expect(
      page.getByRole("button", { name: "Who is this?" }),
    ).toHaveCount(0);
  });
});

test.describe("Names, calculated @high", () => {
  const hit = (label: string, name: string | null) =>
    ({ way: { object: { label, name } } }) as never;

  test("are counted, and those without one come last", () => {
    expect(
      countNames([
        hit("person", null),
        hit("person", null),
        hit("person", "Sam"),
        hit("car", null),
        hit("person", "Nina"),
        hit("person", "Sam"),
        hit("dog", "Rex"),
      ]),
    ).toEqual([
      ["Sam", 2],
      ["Nina", 1],
      ["Rex", 1],
      ["", 2],
    ]);
    expect(nameKeyOf({ label: "car", name: null })).toBeNull();
  });

  test("get into what's already loaded, and nothing else changes", () => {
    const ids = new Set(["a"]);
    const [a, b] = withNamedObjects(
      [{ id: "a", label: "person" }, { id: "b" }],
      ids,
      "Sam",
    ) as { sub_label?: string }[];
    expect(a.sub_label).toBe("Sam");
    expect(b).toEqual({ id: "b" });
    expect(withNamedObjects(undefined, ids, "Sam")).toBeUndefined();
    expect(withNamedReviews(undefined, ids, "Sam")).toBeUndefined();
  });
});
