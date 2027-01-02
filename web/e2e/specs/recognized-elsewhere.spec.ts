/**
 * Recognizing people outside of their own page: the question who somebody is wherever they
 * are shown, the settings, what rules for messages say about it, and the builder.
 */
import type { Page } from "@playwright/test";
import { test, expect, type FrigateApp } from "../fixtures/frigate-test";
import { viewerProfile } from "../fixtures/mock-data/profile";
import { openBuilder } from "../helpers/builder";
import { openPage } from "../helpers/device-detection";
import { MessageServer, openMessages, TELEGRAM } from "../helpers/messages";
import { seen } from "../helpers/people";
import { RecognizingServer } from "../helpers/recognition";
import type { MessageRule } from "../../src/types/messages";
import type { Acquaintance, RecognitionState } from "../../src/types/people";

const SOMEBODY = "event-person-001";

const makeServer = (state: Partial<RecognitionState> = {}) =>
  new RecognizingServer(seen([SOMEBODY, "old/Nina"]), {
    alike: [{ ids: [SOMEBODY], name: "Nina" }],
    state,
  });

/** Everything in it can be reached, and nothing is cut off. */
async function expectToFit(page: Page) {
  const dialog = page
    .getByRole("dialog")
    .filter({ hasText: "New name" })
    .last();
  await expect
    .poll(() =>
      dialog.evaluate((dialog) => {
        const { left, top, right, bottom } = dialog.getBoundingClientRect();
        const [x, y] = [(left + right) / 2, bottom - 8];
        return {
          isInside:
            left >= 0 &&
            top >= 0 &&
            right <= window.innerWidth &&
            bottom <= window.innerHeight,
          // another dialog around it would hide what sticks out
          isWhole: dialog.contains(document.elementFromPoint(x, y)),
        };
      }),
    )
    .toEqual({ isInside: true, isWhole: true });
}

test.describe("Who somebody may be, in Explore @high @mobile", () => {
  async function openDetails(app: FrigateApp, isViewer = false) {
    const server = makeServer();
    const { page } = app;
    await app.installDefaults({
      profile: isViewer ? viewerProfile() : undefined,
    });
    await server.install(page);
    await app.goto("/explore?labels=person");
    await page.locator("[data-start]").first().click();
    await expect(
      page.getByRole("heading", { name: "Tracked Object Details" }),
    ).toBeVisible();
    return { page, server };
  }

  test("is a question that takes two taps, and can be taken back", async ({
    frigateApp,
  }) => {
    const { page, server } = await openDetails(frigateApp);
    const ask = page.getByRole("button", { name: "Is this Nina?" });
    await ask.click();
    await expectToFit(page);
    await page.getByRole("button", { name: "Yes", exact: true }).click();
    await expect(page.getByText("Saved: Nina")).toBeVisible();
    await expect(page.getByText("Person (Nina)")).toBeVisible();
    await expect(ask).toHaveCount(0);

    await page.getByRole("button", { name: "Undo" }).click();
    await expect(page.getByText("It's as it was before")).toBeVisible();
    await expect(page.getByText("Person (Nina)")).toHaveCount(0);
    await expect(ask).toBeVisible();
    expect(server.given).toEqual([
      { ids: [SOMEBODY], name: "Nina" },
      { ids: [SOMEBODY], name: "", scores: {}, is_undo: true },
    ]);
  });

  test("can be somebody else", async ({ frigateApp }) => {
    const { page, server } = await openDetails(frigateApp);
    await page.getByRole("button", { name: "Is this Nina?" }).click();
    const field = page.getByLabel("New name");
    // the dialog behind it has keys of its own
    await field.fill("Rob");
    await field.press("ArrowLeft");
    await field.press("ArrowRight");
    await field.press("i");
    await field.press("n");
    await field.press("Enter");
    await expect(page.getByText("Person (Robin)")).toBeVisible();
    expect(server.given).toEqual([{ ids: [SOMEBODY], name: "Robin" }]);

    await page.getByRole("button", { name: "Change the name" }).click();
    await page.getByRole("button", { name: "Take the name away" }).click();
    await expect(page.getByText("Person (Robin)")).toHaveCount(0);
    expect(server.given.at(-1)).toEqual({ ids: [SOMEBODY], name: "" });
  });

  test("is nothing that viewers get asked", async ({ frigateApp }) => {
    const { page, server } = await openDetails(frigateApp, true);
    await expect(
      page.getByRole("button", { name: /^(Is this|Who is this)/ }),
    ).toHaveCount(0);
    expect(server.asked).toEqual([]);
  });
});

test("Who was there may be Nina, on the page of a camera @high @mobile", async ({
  frigateApp,
}) => {
  test.skip(!frigateApp.isMobile, "On computers, there's no such list");
  const { page } = frigateApp;
  const server = makeServer();
  await server.install(page);
  const now = Date.now() / 1000;
  await page.route(/\/api\/review\?.*limit=8/, (route) =>
    route.fulfill({
      json: [
        {
          ...{ id: "one", camera: "front_door", severity: "detection" },
          ...{ start_time: now - 600, end_time: now - 580 },
          ...{ thumb_path: "/clips/one.webp", has_been_reviewed: false },
          data: {
            ...{ detections: [SOMEBODY], objects: ["person"], audio: [] },
            ...{ zones: [], sub_labels: server.given.map(({ name }) => name) },
          },
        },
      ],
    }),
  );
  await frigateApp.goto("/#front_door");
  const panel = page.getByTestId("phone-camera-panel");
  await panel.getByRole("button", { name: "Is this Nina?" }).click();
  await expectToFit(page);
  await page.getByRole("button", { name: "Yes", exact: true }).click();
  // the question has the name in it as well
  await expect(panel.getByText("Nina", { exact: true })).toBeVisible();
  expect(server.given).toEqual([{ ids: [SOMEBODY], name: "Nina" }]);
});

test.describe("The settings @high @mobile", () => {
  const PAGE = "/settings?page=recognition";

  test("turn it on, and lead to the people", async ({ frigateApp }) => {
    const { page } = frigateApp;
    const server = makeServer({ enabled: false, done: 0 });
    await frigateApp.installDefaults();
    await server.install(page);
    await frigateApp.goto(PAGE);
    const isOn = page.getByRole("switch", { name: "Recognize people" });
    await expect(isOn).not.toBeChecked();
    await isOn.click();
    await expect(isOn).toBeChecked();
    expect(server.saved).toEqual([{ enabled: true }]);

    await page
      .getByRole("link", { name: "Open the page with your people" })
      .click();
    await expect(page).toHaveURL(/\/people$/);
  });

  test("say when a phone only helps on the page with the people", async ({
    frigateApp,
  }) => {
    test.skip(!frigateApp.isMobile, "Computers help on every page");
    const { page } = frigateApp;
    const server = makeServer({ done: 40, waiting: 60 });
    const people = { enabled: true, name_by_face: true };
    await openPage(frigateApp, PAGE, {
      settings: { people },
      mock: (page) =>
        server.install(page, {
          browser_detection: { enabled: true, save: true },
        }),
    });
    await expect(page.getByText("40 of 100 pictures")).toBeVisible();
    await expect(
      page.getByText("To save its battery, this device only helps while"),
    ).toBeVisible();
    await page
      .getByRole("link", { name: "Open the page with your" })
      .last()
      .click();
    await expect(page).toHaveURL(/\/people$/);
  });
});

test.describe("Rules about somebody with a name @high @mobile", () => {
  const hint = (page: Page, text: string) => page.getByText(text);
  const DEPENDS = "It takes an open device or Modal to recognize somebody.";
  const BY_MISTAKE = "this message also comes if they were there";
  const NO_NAMES = "People don't get their names by themselves at the moment";

  type Situation = {
    rule?: Partial<MessageRule>;
    state?: Partial<RecognitionState>;
    hasOwnFaces?: boolean;
    /** Left out if that's not possible at all. */
    arePlatesRead?: boolean;
    /** Who can be recognized by their face. */
    known?: Record<string, Acquaintance>;
  };

  async function openRule(
    app: FrigateApp,
    { rule, state, hasOwnFaces = false, arePlatesRead, known }: Situation,
  ) {
    const server = new MessageServer(
      {
        rules: [{ name: "Nina", names: ["Nina"], ...rule }],
        channels: TELEGRAM,
      },
      {
        face_recognition: { enabled: hasOwnFaces },
        people: { enabled: !!known },
        cameras: { front_door: { plates: { enabled: !!arePlatesRead } } },
      },
    );
    const recognition = makeServer(state).state;
    await app.page.route("**/api/people/known", (route) =>
      route.fulfill({ json: known }),
    );
    const messages = await openMessages(app, server, {
      recognition,
      plates: { available: arePlatesRead !== undefined },
    });
    await messages.rule("Nina").click();
    await expect(messages.nameField).toBeVisible();
    return messages.page;
  }

  test("say what they depend on", async ({ frigateApp }) => {
    const page = await openRule(frigateApp, {});
    await expect(hint(page, DEPENDS)).toBeVisible();
    await expect(hint(page, NO_NAMES)).toHaveCount(0);
  });

  test("say what happens if somebody is recognized too late", async ({
    frigateApp,
  }) => {
    const page = await openRule(frigateApp, {
      rule: { nobody: true, start: "15:00", end: "17:00" },
    });
    await expect(hint(page, BY_MISTAKE)).toBeVisible();
  });

  test("lead to the settings if nobody gets recognized", async ({
    frigateApp,
  }) => {
    const page = await openRule(frigateApp, { state: { enabled: false } });
    await expect(hint(page, NO_NAMES)).toBeVisible();
    await expect(
      page.getByRole("link", { name: "Turn it on" }),
    ).toHaveAttribute("href", /page=recognition$/);
  });

  test("say nothing about it if it doesn't matter", async ({ frigateApp }) => {
    // the server recognizes faces itself
    const page = await openRule(frigateApp, {
      state: { enabled: false },
      hasOwnFaces: true,
    });
    await expect(page.getByText("People you gave a name")).toBeVisible();
    await expect(hint(page, NO_NAMES)).toHaveCount(0);
    await expect(hint(page, DEPENDS)).toHaveCount(0);
  });

  test("say how certain it is that somebody is a stranger", async ({
    frigateApp,
  }) => {
    const { page } = frigateApp;
    const LOOK = "to look at somebody's face";
    const PLATE = "Without a clear plate, there's no message";
    const strangers = { names: [], strangers: true };
    const anna = { faces: 3, sightings: 5 };
    await openRule(frigateApp, {
      rule: strangers,
      arePlatesRead: true,
      known: { Anna: anna },
    });
    await expect(hint(page, LOOK)).toBeVisible();
    await expect(hint(page, PLATE)).toBeVisible();

    await openRule(frigateApp, {
      rule: { ...strangers, objects: ["person"] },
      arePlatesRead: true,
      known: { Anna: { ...anna, faces: 0 } },
    });
    await expect(hint(page, "Nobody has a name yet whose face")).toBeVisible();
    await expect(
      page.getByRole("link", { name: "Give people names" }),
    ).toHaveAttribute("href", /\/people$/);
    await expect(hint(page, LOOK)).toHaveCount(0);
    await expect(hint(page, PLATE)).toHaveCount(0);

    await openRule(frigateApp, {
      rule: strangers,
      state: { enabled: false },
      arePlatesRead: false,
    });
    await expect(hint(page, NO_NAMES)).toBeVisible();
    await expect(hint(page, "License plates aren't read")).toBeVisible();
  });

  test("say what a license plate depends on", async ({ frigateApp }) => {
    const { page } = frigateApp;
    const readsPlate = hint(page, "to read a license plate. If that happens");
    await openRule(frigateApp, {
      rule: { objects: ["car"] },
      arePlatesRead: true,
    });
    await expect(readsPlate).toBeVisible();
    await expect(hint(page, DEPENDS)).toHaveCount(0);

    // it's clear enough what that is
    await openRule(frigateApp, {
      rule: { names: ["AB 123"] },
      arePlatesRead: true,
    });
    await expect(readsPlate).toBeVisible();
    await expect(hint(page, DEPENDS)).toHaveCount(0);

    await openRule(frigateApp, {
      rule: { names: ["Nina", "AB 123"] },
      arePlatesRead: false,
    });
    await expect(hint(page, DEPENDS)).toBeVisible();
    await expect(hint(page, "License plates aren't read")).toBeVisible();
    await expect(
      page.getByRole("link", { name: "Turn it on" }),
    ).toHaveAttribute("href", /page=globalPlates$/);
  });
});

test("The builder leads to it @high", async ({ frigateApp }) => {
  test.skip(frigateApp.isMobile, "It's the same block on a phone");
  const { page } = frigateApp;
  const builder = await openBuilder(frigateApp);
  await builder.block("Known people").click();
  await expect(
    page.getByRole("heading", { name: "On open devices, or at Modal" }),
  ).toBeVisible();
});
