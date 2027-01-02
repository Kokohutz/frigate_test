/**
 * People who are recognized: what's suggested, checking names that came by themselves,
 * and turning it on and off.
 */
import type { Page } from "@playwright/test";
import { test, expect } from "../fixtures/frigate-test";
import { viewerProfile } from "../fixtures/mock-data/profile";
import { expectKept } from "../helpers/kept";
import { MessageServer, TELEGRAM } from "../helpers/messages";
import { PeoplePage, seen } from "../helpers/people";
import { RecognizingServer } from "../helpers/recognition";
import {
  arrange,
  choosePictures,
  findUndone,
} from "../../src/lib/people-recognition/suggestions";
import {
  linkToGroup,
  linkToPerson,
  linkToRecognized,
  readGroup,
  readIsRecognized,
  readPerson,
} from "../../src/lib/people";
import type { Suggestion } from "../../src/types/people";

/** Somebody who comes by all the time, somebody else, and Nina, who's known. */
const makeServer = () =>
  new RecognizingServer(
    seen(["a", "b", "c", "x", "y", "z", "alone", "old/Nina"]),
    {
      alike: [{ ids: ["a", "b", "c"], name: "Nina" }, { ids: ["x", "y", "z"] }],
    },
  );

/** A server that takes as long as the test wants to tell who's known, and who may be. */
class SlowServer extends RecognizingServer {
  answer = () => {};
  private readonly isDone = new Promise<void>((resolve) => {
    this.answer = resolve;
  });

  override async install(page: Page, settings = {}) {
    await super.install(page, settings);
    await page.route(/\/api\/(people\/groups|names\?.*)$/, async (route) => {
      await this.isDone;
      await route.fallback();
    });
  }
}

/** The question about somebody. */
const question = (page: Page, title: string) =>
  page.getByRole("listitem").filter({
    has: page.getByRole("heading", { level: 4, name: title, exact: true }),
  });

/** What all the questions say. */
const questions = (page: Page) =>
  page.getByRole("listitem").getByRole("heading", { level: 4 });

test.describe("Who may be the same person @high @mobile", () => {
  /** What's asked, in the order in which it has to stay. */
  const BOTH = ["Is this Nina?", "Who is this?"];

  test("can be told with a single click, and taken back", async ({
    frigateApp,
  }) => {
    const people = new PeoplePage(frigateApp);
    const { page } = people;
    const server = makeServer();
    await people.open(server);
    const nina = question(page, "Is this Nina?");
    await expect(nina).toContainText("3 pictures, the clothes are similar");
    await expect(people.tiles).toHaveCount(7);

    await nina.getByRole("button", { name: "Yes" }).click();
    await expect(nina).toHaveCount(0);
    await expect(people.tiles).toHaveCount(4);
    await expect(page.getByText("Saved: Nina, 3 times")).toBeVisible();
    // the other question is still there
    await expect(question(page, "Who is this?")).toBeVisible();

    await people.undo();
    await expect(questions(page)).toHaveText(BOTH);
    await expect(people.tiles).toHaveCount(7);
    const ids = ["a", "b", "c"];
    expect(server.given).toEqual([
      { ids, name: "Nina" },
      { ids, name: "", scores: {}, is_undo: true },
    ]);
  });

  test("can be somebody else, and that can be taken back", async ({
    frigateApp,
  }) => {
    const people = new PeoplePage(frigateApp);
    const { page } = people;
    const server = makeServer();
    await people.open(server);
    const nina = question(page, "Is this Nina?");
    await nina.getByRole("button", { name: "No" }).click();
    await expect(nina).toHaveCount(0);
    await expect(page.getByText("Noted: that isn't Nina")).toBeVisible();
    // they still have no name
    await expect(people.tiles).toHaveCount(7);

    await people.undo();
    await expect(page.getByText("It's as it was before")).toBeVisible();
    await expect(questions(page)).toHaveText(BOTH);
    const answer = { path: "not", ids: ["a", "b", "c"], name: "Nina" };
    expect(server.answers).toEqual([
      { ...answer, is_undo: false },
      { ...answer, is_undo: true },
    ]);
    expect(server.given).toEqual([]);
  });

  test("can be a stranger who gets a name, or who doesn't matter", async ({
    frigateApp,
  }) => {
    const people = new PeoplePage(frigateApp);
    const { page } = people;
    const server = makeServer();
    await people.open(server);
    const stranger = question(page, "Who is this?");
    await expect(stranger).toContainText(
      "3 pictures, probably always the same person",
    );
    await stranger.getByRole("button", { name: "Don't ask again" }).click();
    await expect(stranger).toHaveCount(0);
    await people.undo();
    await expect(stranger).toBeVisible();
    const answer = { path: "ignore", ids: ["x", "y", "z"] };
    expect(server.answers).toEqual([
      { ...answer, is_undo: false },
      { ...answer, is_undo: true },
    ]);

    await stranger.getByRole("button", { name: "Give a name" }).click();
    await expect(page.getByText("3 pictures get this name.")).toBeVisible();
    await people.name.fill("Robin");
    await people.name.press("Enter");
    await expect(people.dialog).toHaveCount(0);
    await expect(stranger).toHaveCount(0);
    await expect(people.person("Robin")).toBeAttached();
    expect(server.given).toEqual([{ ids: ["x", "y", "z"], name: "Robin" }]);
  });

  test("is asked of a few first, and of all if somebody wants that", async ({
    frigateApp,
  }) => {
    const people = new PeoplePage(frigateApp);
    const { page } = people;
    const names = ["Ada", "Ben", "Cleo", "Dan", "Eve"];
    await people.open(
      new RecognizingServer(
        seen(names.flatMap((name) => [`of-${name}`, `known-${name}/${name}`])),
        { alike: names.map((name) => ({ ids: [`of-${name}`], name })) },
      ),
    );
    const asked = questions(page);
    const count = frigateApp.isMobile ? 2 : 3;
    await expect(asked).toHaveCount(count);
    await people.button("Show all 5").click();
    await expect(asked).toHaveCount(5);
    await people.button("Show fewer").click();
    await expect(asked).toHaveCount(count);

    // another one takes the place
    await question(page, "Is this Ada?")
      .getByRole("button", { name: "Yes" })
      .click();
    await expect(asked.first()).toHaveText("Is this Ben?");
    await expect(asked).toHaveCount(count);
  });

  test("doesn't push the pictures away when it's known later", async ({
    frigateApp,
  }) => {
    const people = new PeoplePage(frigateApp);
    const { page } = people;
    const { seen, alike } = makeServer();
    const server = new SlowServer(seen, { alike });
    await page.addInitScript(() => {
      new MutationObserver((_, observer) => {
        const tile = document.querySelector('[id^="sighting-"]');

        if (tile) {
          const { top } = tile.getBoundingClientRect();
          document.documentElement.dataset.firstTop = String(top);
          observer.disconnect();
        }
      }).observe(document, { childList: true, subtree: true });
    });
    const pictures = page.waitForResponse(/names\/sightings\?.*limit=60/);
    await people.open(server);
    await pictures;
    server.answer();
    await expect(question(page, "Is this Nina?")).toBeVisible();
    await expect(people.person("Nina")).toBeAttached();
    await expect(people.tiles).toHaveCount(7);
    const { y } = (await people.tiles.first().boundingBox())!;
    const first = await page.locator("html").getAttribute("data-first-top");
    expect(Number(first)).toBeCloseTo(y, 0);
  });

  test("doesn't keep the pictures back for long", async ({ frigateApp }) => {
    const people = new PeoplePage(frigateApp);
    const { seen, alike } = makeServer();
    await people.open(new SlowServer(seen, { alike }));
    await expect(people.tiles).toHaveCount(7);
    await expect(questions(people.page)).toHaveCount(0);
  });

  test("is asked on somebody's own page, too", async ({ frigateApp }) => {
    const people = new PeoplePage(frigateApp);
    const { page } = people;
    const server = makeServer();
    await people.open(server, {}, "/people?name=Nina");
    await expect(questions(page)).toHaveText("Is this Nina, too?");
    await expect(people.tiles).toHaveCount(1);
    await people.button("Yes").click();
    await expect(people.tiles).toHaveCount(4);
    await people.undo();
    await expect(people.tiles).toHaveCount(1);
  });

  test("tells who's asked about as soon as there's somebody", async ({
    frigateApp,
  }) => {
    const people = new PeoplePage(frigateApp);
    const { page } = people;
    const server = makeServer();
    const { alike } = server;
    server.alike = [];
    await page.clock.install();
    await people.open(server);
    await expect(
      page.getByText(/^Right now, there's nobody who was seen several times/),
    ).toBeVisible();

    // others were looked at in the meantime
    server.state = { ...server.state, done: 45 };
    server.alike = alike;
    await page.clock.runFor(30_000);
    await expect(question(page, "Is this Nina?")).toBeVisible();
  });

  test("all of them are where they were after an answer is undone", async ({
    frigateApp,
  }) => {
    const people = new PeoplePage(frigateApp);
    const { page } = people;
    const [nina, stranger] = makeServer().alike;
    const others = [
      { ids: ["s"], name: "Sam" },
      { ids: ["v", "w"] },
      { ids: ["r"], name: "Robin" },
    ];
    const server = new RecognizingServer(
      seen([
        ...["a", "b", "c", "x", "y", "z", "s", "v", "w", "r"],
        ...["old/Nina", "older/Sam", "oldest/Robin"],
      ]),
      { alike: [nina, stranger, ...others] },
    );
    const ALL = [
      ...["Is this Nina?", "Who is this?", "Is this Sam?"],
      ...["Who is this?", "Is this Robin?"],
    ];
    await people.open(server);
    await page.getByRole("button", { name: "Show all 5" }).click();
    await expect(questions(page)).toHaveText(ALL);

    // that's also what tells who somebody else may be
    server.alike = [others[1], others[2], stranger];
    await question(page, "Is this Nina?")
      .getByRole("button", { name: "Yes" })
      .click();
    await expect(questions(page)).toHaveText([ALL[1], ALL[3], ALL[4]]);
    const place = questions(page).first().locator("xpath=ancestor::li");
    await expect(place).toContainText("3 pictures");

    server.alike = [others[1], others[2], stranger, others[0], nina];
    await people.undo();
    await expect(questions(page)).toHaveText(ALL);
  });

  test("doesn't get more pictures while somebody types a name", async ({
    frigateApp,
  }) => {
    const people = new PeoplePage(frigateApp);
    const { page } = people;
    const server = makeServer();
    await page.clock.install();
    await people.open(server);
    const stranger = question(page, "Who is this?");
    await stranger.getByRole("button", { name: "Give a name" }).click();
    await expect(people.name).toBeVisible();

    server.state = { ...server.state, done: 41 };
    server.alike[1].ids.push("alone");
    const answer = page.waitForResponse("**/api/people/groups");
    await page.clock.runFor(30_000);
    await answer;
    await expect(page.getByText("3 pictures get this name.")).toBeVisible();
    await people.name.fill("Robin");
    await people.name.press("Enter");
    await expect(people.dialog).toHaveCount(0);
    expect(server.given).toEqual([{ ids: ["x", "y", "z"], name: "Robin" }]);

    // now it's about who came meanwhile
    await page.clock.runFor(1000);
    await expect(stranger).toContainText("1 picture");
  });

  test.describe("if it couldn't be saved", () => {
    test.use({ expectedErrors: [/500|Internal Server Error/] });

    test("can be told again", async ({ frigateApp }) => {
      const people = new PeoplePage(frigateApp);
      const { page } = people;
      const server = makeServer();
      await people.open(server);
      const nina = question(page, "Is this Nina?");
      const no = nina.getByRole("button", { name: "No" });
      await expect(no).toBeVisible();
      server.isBroken = true;
      await no.click();
      await expect(
        page.getByText("That didn't work. Please try again."),
      ).toBeVisible();
      await expect(no).toBeEnabled();
      server.isBroken = false;
      await no.click();
      await expect(nina).toHaveCount(0);
    });
  });
});

test.describe("All the pictures of a suggestion @high @mobile", () => {
  test("whoever is somebody else can be left out", async ({ frigateApp }) => {
    const people = new PeoplePage(frigateApp);
    const { page } = people;
    const server = makeServer();
    await people.open(server);
    await question(page, "Is this Nina?")
      .getByRole("link", { name: "Show all 3 pictures" })
      .click();
    await expect(page).toHaveURL(/\/people\?same=a$/);
    await expect(people.title).toHaveText("Is this Nina?");
    await expect(page.getByText("3 of 3 chosen")).toBeVisible();
    await expect(people.shown).toHaveCount(3);

    await people.shown.nth(1).click();
    await expect(page.getByText("2 of 3 chosen")).toBeVisible();
    await expect(people.shown.nth(1)).toHaveAttribute("aria-pressed", "false");
    await people.button("Yes, that's Nina").click();
    await expect(people.title).toHaveText("No name yet");
    await expect(page).toHaveURL(/\/people$/);
    // the one who was left out isn't asked about again
    await expect(question(page, "Is this Nina?")).toHaveCount(0);
    await expect(people.shown).toHaveCount(5);
    const named = { ids: ["a", "c"], name: "Nina" };
    const refused = { path: "not", ids: ["b"], name: "Nina" };
    expect(server.given).toEqual([named]);
    expect(server.answers).toEqual([refused]);

    // everything about it is taken back
    await people.undo();
    await expect(question(page, "Is this Nina?")).toContainText("3 pictures");
    await expect(people.shown).toHaveCount(7);
    expect(server.given.at(-1)).toEqual({
      ...{ ...named, name: "", scores: {}, is_undo: true },
    });
    expect(server.answers.at(-1)).toEqual({ ...refused, is_undo: true });
  });

  test("it can be nobody of them", async ({ frigateApp }) => {
    const people = new PeoplePage(frigateApp);
    const { page } = people;
    const server = makeServer();
    await people.open(server, {}, "/people?same=c");
    await expect(people.title).toHaveText("Is this Nina?");
    await expect(people.shown).toHaveCount(3);

    for (const tile of await people.shown.all()) {
      await tile.click();
    }

    await people.button("None of them is Nina").click();
    await expect(people.title).toHaveText("No name yet");
    expect(server.answers).toEqual([
      { path: "not", ids: ["a", "b", "c"], name: "Nina", is_undo: false },
    ]);
    await expect(question(page, "Is this Nina?")).toHaveCount(0);
  });

  test("strangers get a name there", async ({ frigateApp }) => {
    const people = new PeoplePage(frigateApp);
    const { page } = people;
    const server = makeServer();
    await people.open(server, {}, "/people?same=x");
    await expect(people.title).toHaveText("Who is this?");
    await people.shown.first().click();
    await people.button("Give a name").click();
    await expect(page.getByText("2 pictures get this name.")).toBeVisible();
    await people.name.fill("Robin");
    await people.name.press("Enter");
    await expect(people.title).toHaveText("No name yet");
    expect(server.given).toEqual([{ ids: ["y", "z"], name: "Robin" }]);
    expect(server.answers).toEqual([
      { path: "not", ids: ["x"], name: "Robin" },
    ]);
  });

  test("it leads back to where somebody was", async ({ frigateApp }) => {
    const people = new PeoplePage(frigateApp);
    const { page } = people;
    await people.open(makeServer());
    const link = question(page, "Is this Nina?").getByRole("link");
    await link.click();
    await expect(people.title).toHaveText("Is this Nina?");
    await people.button("Cancel").click();
    await expect(people.title).toHaveText("No name yet");
    await link.click();
    await expect(people.title).toHaveText("Is this Nina?");
    await page.goBack();
    await expect(people.title).toHaveText("No name yet");

    // it's still the same one after the page was loaded again
    await link.click();
    await expect(people.title).toHaveText("Is this Nina?");
    await page.reload();
    await expect(people.title).toHaveText("Is this Nina?");

    // nobody knows any more who was meant
    await page.goto("/people?same=nobody");
    await expect(people.title).toHaveText("No name yet");
    await expect(page).toHaveURL(/\/people$/);
  });
});

test.describe("Names that came by themselves @high @mobile", () => {
  /** Three of them were recognized, and one was named by somebody. */
  const makeHome = () =>
    new RecognizingServer([
      ...seen(["a/Nina", "b/Nina", "c/Nina"], { score: 0.97 }),
      ...seen(["hand/Nina", "other/Sam", "stranger"]),
    ]);

  const NOTE = "3 of them got this name by themselves.";

  test("can be checked, and that can be taken back", async ({ frigateApp }) => {
    const people = new PeoplePage(frigateApp);
    const { page } = people;
    const server = makeHome();
    await people.open(server, {}, "/people?name=Nina");
    await expect(page.getByText(NOTE)).toBeVisible();
    await expect(people.shown).toHaveCount(4);
    await page.getByRole("link", { name: "Check them" }).click();
    await expect(people.title).toHaveText("Is this always Nina?");
    await expect(people.shown).toHaveCount(3);

    await people.shown.nth(1).click();
    await people.button("Yes, that's Nina").click();
    await expect(people.title).toHaveText("Nina");
    await expect(people.shown).toHaveCount(3);
    await expect(page.getByText(/got this name by/)).toHaveCount(0);
    expect(server.given).toEqual([
      { ids: ["a", "c"], name: "Nina" },
      { ids: ["b"], name: "" },
    ]);

    // it's as if nobody had checked them
    await people.undo();
    await expect(people.shown).toHaveCount(4);
    await expect(page.getByText(NOTE)).toBeVisible();
    expect(server.given).toHaveLength(3);
    expect(server.given.at(-1)).toEqual({
      ids: ["a", "c", "b"],
      name: "Nina",
      scores: { a: 0.97, b: 0.97, c: 0.97 },
      is_undo: true,
    });
  });

  test("can all be wrong", async ({ frigateApp }) => {
    const people = new PeoplePage(frigateApp);
    const { page } = people;
    const server = makeHome();
    await people.open(server, {}, "/people?name=Nina&only=recognized");
    await expect(people.shown).toHaveCount(3);

    for (const tile of await people.shown.all()) {
      await tile.click();
    }

    await people.button("None of them is Nina").click();
    await expect(people.title).toHaveText("Nina");
    await expect(page.getByText("3 have no name any more")).toBeVisible();
    await expect(people.shown).toHaveCount(1);
    expect(server.given).toEqual([{ ids: ["a", "b", "c"], name: "" }]);
  });

  test("lead back if there's nobody to check", async ({ frigateApp }) => {
    const people = new PeoplePage(frigateApp);
    await people.open(makeHome(), {}, "/people?name=Sam&only=recognized");
    await expect(people.title).toHaveText("Sam");
    await expect(people.page).toHaveURL(/\/people\?name=Sam$/);
  });

  test("say so on their picture, and can be right", async ({ frigateApp }) => {
    const people = new PeoplePage(frigateApp);
    const { page, dialog } = people;
    const server = makeHome();
    await people.open(server, {}, "/people?name=Nina");
    await people.tile("b").click();
    const note = dialog.getByText("Got this name by itself, 97% certain.");
    await expect(note).toBeVisible();
    await dialog.getByRole("button", { name: "That's right" }).click();
    await expect(note).toHaveCount(0);
    await expect(dialog).toBeVisible();
    await people.undo();
    await expect(note).toBeVisible();
    expect(server.given).toEqual([
      { ids: ["b"], name: "Nina" },
      { ids: ["b"], name: "Nina", scores: { b: 0.97 }, is_undo: true },
    ]);

    // nobody has to say that about a name that was given
    await page.keyboard.press("Escape");
    await people.tile("hand").click();
    await expect(
      dialog.getByRole("button", { name: "That's somebody else" }),
    ).toBeVisible();
    await expect(dialog.getByText(/by itself/)).toHaveCount(0);
  });

  test("need a face for more than a day", async ({ frigateApp }) => {
    const people = new PeoplePage(frigateApp);
    const { page } = people;
    const server = new RecognizingServer(seen(["a/Nina", "b/Sam"]), {
      known: {
        Nina: { faces: 0, sightings: 1 },
        Sam: { faces: 1, sightings: 1 },
      },
    });
    await people.open(server, {}, "/people?name=Nina");
    const hint = page.getByText(/^Only the clothes of Nina are known so far/);
    await expect(hint).toBeVisible();
    await people.person("Sam").click();
    await expect(people.title).toHaveText("Sam");
    await expect(hint).toHaveCount(0);
  });

  test("don't change anything while somebody is busy", async ({
    frigateApp,
  }) => {
    const people = new PeoplePage(frigateApp);
    const { page, dialog, name } = people;
    const server = makeServer();
    await page.clock.install();
    await people.open(server);
    await people.tile("alone").click();
    await name.fill("Ro");

    // two are recognized in the meantime, also the one who's open
    for (const id of ["alone", "a"]) {
      const one = server.seen.find((one) => one.id === id)!;
      Object.assign(one, { name: "Nina", score: 0.98 });
      const update = { type: "face", id, name: "Nina", score: 0.98 };
      frigateApp.ws.send("tracked_object_update", JSON.stringify(update));
    }

    await page.clock.runFor(10_000);
    await expect(name).toHaveValue("Ro");
    await people.expectOpen("alone");
    await expect(people.tiles).toHaveCount(7);
    await page.keyboard.press("Escape");
    await expect(dialog).toHaveCount(0);
    await expect(people.tiles).toHaveCount(5);
  });
});

test.describe("Is it who it looks like? @high @mobile", () => {
  test("is asked in front of a picture", async ({ frigateApp }) => {
    const people = new PeoplePage(frigateApp);
    const { dialog } = people;
    const server = makeServer();
    await people.open(server);
    await people.tile("b").click();
    const ask = dialog.getByText("Is this Nina?");
    await expect(ask).toBeVisible();
    await dialog.getByRole("button", { name: "No", exact: true }).click();
    await expect(ask).toHaveCount(0);
    await people.expectOpen("b");
    await people.undo();
    await expect(ask).toBeVisible();

    await dialog.getByRole("button", { name: "Yes", exact: true }).click();
    // there's one more who may be her
    await people.expectOpen("c");
    await expect(ask).toBeVisible();
    expect(server.given).toEqual([{ ids: ["b"], name: "Nina" }]);
    expect(server.answers.map(({ is_undo }) => is_undo)).toEqual([false, true]);
  });
});

test.describe("Whether people are recognized @high @mobile", () => {
  test("it's offered until somebody has decided", async ({ frigateApp }) => {
    const people = new PeoplePage(frigateApp);
    const { page, dialog } = people;
    const server = makeServer();
    server.state = { ...server.state, enabled: false, done: 0 };
    await people.open(server);
    const offer = page.getByRole("region", {
      name: "Let Frigate recognize people",
    });
    await expect(offer).toBeVisible();
    await expect(questions(page)).toHaveCount(0);
    await offer.getByRole("button", { name: "Not now" }).click();
    await expect(offer).toHaveCount(0);
    await expectKept(page, "recognition-offer-is-known");
    await page.reload();
    await expect(people.tiles).toHaveCount(7);
    await expect(offer).toHaveCount(0);

    // that's no reason to hide it
    await people.button("Recognition is off").click();
    await dialog.getByRole("switch", { name: "Recognize people" }).click();
    await expect(dialog.getByRole("switch")).toHaveCount(2);
    expect(server.saved).toEqual([{ enabled: true }]);
    await page.keyboard.press("Escape");
    await expect(people.button("Recognition is on")).toBeVisible();
    await expect(question(page, "Is this Nina?")).toBeVisible();
  });

  test("the offer turns it on", async ({ frigateApp }) => {
    const people = new PeoplePage(frigateApp);
    const { page } = people;
    const server = makeServer();
    server.state = { ...server.state, enabled: false, done: 0 };
    await people.open(server);
    await people.button("Turn on").click();
    await expect(page.getByText("Let Frigate recognize people")).toHaveCount(0);
    await expect(question(page, "Is this Nina?")).toBeVisible();
    expect(server.saved).toEqual([{ enabled: true }]);
  });

  test("it shows how far it is, and asks before it names anybody", async ({
    frigateApp,
  }) => {
    const people = new PeoplePage(frigateApp);
    const { page, dialog } = people;
    const server = makeServer();
    server.state = {
      ...server.state,
      ...{ done: 250, waiting: 750, active: ["another page"] },
    };
    await people.open(server);
    await expect(
      page.getByText("250 of 1,000 pictures looked at"),
    ).toBeVisible();
    await people.button("Recognition is on").click();
    await expect(
      dialog.getByRole("progressbar", {
        name: "250 of 1,000 pictures looked at",
      }),
    ).toHaveAttribute("aria-valuenow", "25");
    await expect(dialog.getByText(/^At work: .*another device$/)).toBeVisible();
    await dialog.getByRole("switch", { name: /without asking/ }).click();
    await expect(
      dialog.getByRole("switch", { name: /without asking/ }),
    ).not.toBeChecked();
    expect(server.saved).toEqual([{ name_by_face: false }]);
    await expect(
      dialog.getByRole("link", { name: "What it saves, and what to keep" }),
    ).toHaveAttribute("href", /\/guides\/people#recognize$/);
  });

  test("it can be turned off, and everything learned deleted", async ({
    frigateApp,
  }) => {
    const people = new PeoplePage(frigateApp);
    const { page, dialog } = people;
    const server = makeServer();
    await people.open(server);
    await people.button("Recognition is on").click();
    await expect(
      dialog.getByText("All 40 pictures were looked at."),
    ).toBeVisible();
    await dialog.getByRole("switch", { name: "Recognize people" }).click();
    const saved = dialog.getByText(/from 40 pictures is still saved\.$/);
    await expect(saved).toBeVisible();
    expect(server.saved).toEqual([{ enabled: false }]);

    await dialog.getByRole("button", { name: "Delete it" }).click();
    await expect(
      dialog.getByText(/^Delete everything that was learned\?/),
    ).toBeVisible();
    await dialog.getByRole("button", { name: "Cancel" }).click();
    await expect(saved).toBeVisible();
    expect(server.hasForgotten).toBe(false);
    await dialog.getByRole("button", { name: "Delete it" }).click();
    await dialog.getByRole("button", { name: "Delete", exact: true }).click();
    await expect(page.getByText("What was learned is deleted")).toBeVisible();
    await expect(saved).toHaveCount(0);
    expect(server.hasForgotten).toBe(true);
    await page.keyboard.press("Escape");
    await expect(questions(page)).toHaveCount(0);
  });

  test("there's nothing about it if it isn't possible", async ({
    frigateApp,
  }) => {
    const people = new PeoplePage(frigateApp);
    const { page } = people;
    const server = makeServer();
    Object.assign(server.state, { enabled: false, available: false });
    await people.open(server);
    await expect(people.tiles).toHaveCount(7);
    await expect.poll(() => server.asked).toContain("people");
    await expect(page.getByText("Let Frigate recognize people")).toHaveCount(0);
    await expect(
      page.getByRole("button", { name: /^Recognition is/ }),
    ).toHaveCount(0);
  });

  test("viewers don't get to see any of it", async ({ frigateApp }) => {
    const people = new PeoplePage(frigateApp);
    const { page, dialog } = people;
    const server = makeServer();
    Object.assign(server.seen.at(-1)!, { score: 0.97 });
    await people.open(server, { profile: viewerProfile() });
    await expect(people.tiles).toHaveCount(7);
    await expect(questions(page)).toHaveCount(0);
    await people.tile("a").click();
    await expect(dialog.getByRole("link", { name: "History" })).toBeVisible();
    await page.keyboard.press("Escape");
    await people.person("Nina").click();
    await expect(people.title).toHaveText("Nina");
    await expect(people.tiles).toHaveCount(1);
    await expect(page.getByRole("link", { name: "Check them" })).toHaveCount(0);
    await expect(
      page.getByRole("button", { name: /^Recognition is/ }),
    ).toHaveCount(0);
    expect(server.asked).toEqual([]);

    // not with an address from an admin either
    await page.goto("/people?name=Nina&only=recognized");
    await expect(people.title).toHaveText("Nina");
    await page.goto("/people?same=a");
    await expect(people.title).toHaveText("No name yet");
  });
});

test.describe("Messages about strangers @high @mobile", () => {
  const TELL = "Tell me about strangers";

  test("start where those without a name are", async ({ frigateApp }) => {
    const people = new PeoplePage(frigateApp);
    const { page } = people;
    await people.open(makeServer());
    const messages = new MessageServer(
      { channels: TELEGRAM },
      { people: { enabled: true } },
    );
    await messages.install(page);
    await page.reload();
    await page.getByRole("button", { name: TELL }).click();
    await expect(people.dialog).toContainText("Unknown people");
    await people.button("Save").click();
    await expect(
      page.getByRole("link", { name: "You'll be told about strangers" }),
    ).toBeVisible();
    expect(messages.rule).toMatchObject({
      ...{ objects: ["person"], strangers: true, names: [] },
    });

    await people.person("Nina").click();
    await expect(people.title).toHaveText("Nina");
    await expect(page.getByText("about strangers")).toHaveCount(0);
  });

  test("aren't offered while everybody is one", async ({ frigateApp }) => {
    const people = new PeoplePage(frigateApp);
    await people.open(new RecognizingServer(seen(["a", "b"])));
    await expect(people.tiles).toHaveCount(2);
    await expect(people.page.getByRole("button", { name: TELL })).toHaveCount(
      0,
    );
  });
});

test.describe("The page fits with suggestions @high @mobile", () => {
  const SIZES = [
    { width: 320, height: 568 },
    { width: 390, height: 844 },
    { width: 844, height: 390 },
    { width: 820, height: 1180 },
    { width: 1280, height: 800 },
  ];
  const NAME = "Somebody with a rather long name";

  for (const size of SIZES) {
    test(`on ${size.width} × ${size.height}`, async ({ frigateApp }) => {
      const people = new PeoplePage(frigateApp);
      const { page, dialog } = people;
      await page.setViewportSize(size);
      const ids = Array.from({ length: 40 }, (_, i) => `id${i}`);
      const server = new RecognizingServer(
        [
          ...seen(ids),
          ...seen([`known/${NAME}`]),
          ...seen([`itself/${NAME}`], { score: 0.97 }),
        ],
        {
          alike: [
            { ids: ids.slice(0, 20), name: NAME, by: ["face", "clothes"] },
            { ids: ids.slice(20, 34) },
          ],
          known: { [NAME]: { faces: 0, sightings: 1 } },
          state: { done: 40, waiting: 123_456 },
        },
      );
      await people.open(server);

      /** Nothing may leave the window, or be on top of something else. */
      const expectToFit = async () => {
        await expect
          .poll(() =>
            page.evaluate(() => {
              const root = document.documentElement;
              const box = (element: Element) => element.getBoundingClientRect();
              const isVisible = (element: Element) =>
                element.checkVisibility({ visibilityProperty: true });
              const wide = [
                ...document.querySelectorAll("main button, main a, h2, h4"),
              ].filter(
                (part) =>
                  isVisible(part) &&
                  !part.closest("nav") &&
                  (box(part).left < 0 || box(part).right > window.innerWidth),
              );
              const buttons = [
                ...document.querySelectorAll(
                  "header button, header a, li button",
                ),
              ].filter(isVisible);
              const covered = buttons.filter((one, i) =>
                buttons.slice(i + 1).some((other) => {
                  const [a, b] = [box(one), box(other)];
                  return (
                    !one.contains(other) &&
                    a.left < b.right - 1 &&
                    b.left < a.right - 1 &&
                    a.top < b.bottom - 1 &&
                    b.top < a.bottom - 1
                  );
                }),
              );
              return {
                isTooWide: root.scrollWidth > window.innerWidth,
                wide: wide.map(({ textContent }) => textContent),
                covered: covered.map(({ textContent }) => textContent),
              };
            }),
          )
          .toEqual({ isTooWide: false, wide: [], covered: [] });
      };

      const theirs = question(page, `Is this ${NAME}?`);
      await expect(theirs).toBeVisible();
      await expectToFit();
      await theirs.getByRole("link").click();
      await expect(page.getByText("20 of 20 chosen")).toBeVisible();
      await expect(people.button("Cancel")).toBeInViewport({ ratio: 1 });
      await expectToFit();

      await page.goto(linkToPerson({ label: "person", name: NAME }));
      await expect(
        page.getByRole("link", { name: "Check them" }),
      ).toBeVisible();
      await expect(people.button("Name several")).toBeVisible();
      await expectToFit();

      await people.button("Recognition is on").click();
      await expect(dialog.getByRole("switch")).toHaveCount(2);
      const link = dialog.getByRole("link", { name: /^What it saves/ });
      await link.scrollIntoViewIfNeeded();
      await expect(link).toBeInViewport({ ratio: 1 });
      await expectToFit();
    });
  }
});

test.describe("What's asked @high", () => {
  const suggest = (name: string | null, ...ids: string[]): Suggestion => ({
    ...{ name, by: ["clothes"], sightings: seen(ids) },
  });
  const look = (questions: ReturnType<typeof arrange>) =>
    questions.map(({ name, sightings }) =>
      [name ?? "?", ...sightings.map(({ id }) => id)].join(" "),
    );

  test("stays in its place while there are more pictures", () => {
    const shown = arrange(
      [],
      [suggest("Nina", "a"), suggest(null, "x", "y"), suggest("Sam", "s")],
    );
    expect(look(shown)).toEqual(["Nina a", "? x y", "Sam s"]);

    // Sam was seen more often now, and there's somebody new
    const next = arrange(shown, [
      suggest("Eve", "e"),
      suggest("Sam", "s", "t", "u"),
      suggest(null, "z", "y", "x"),
      suggest("Nina", "a", "b"),
    ]);
    expect(look(next)).toEqual(["Nina a b", "? z y x", "Sam s t u", "Eve e"]);
    expect(next.slice(0, 3).map(({ key }) => key)).toEqual(
      shown.map(({ key }) => key),
    );
  });

  test("goes away once it's answered, and can become two questions", () => {
    const shown = arrange(
      [],
      [suggest("Nina", "a"), suggest(null, "x", "y", "z")],
    );
    const next = arrange(shown, [suggest(null, "y"), suggest(null, "x", "z")]);
    expect(look(next)).toEqual(["? y", "? x z"]);
    expect(new Set(next.map(({ key }) => key)).size).toBe(2);
  });

  test("is known again if an answer is undone", () => {
    const all = [
      ...[suggest("Nina", "a", "b"), suggest(null, "x", "y")],
      ...[suggest("Sam", "s"), suggest(null, "v", "w")],
    ];
    const shown = arrange([], all);
    const answered = shown.map((question) => ({ question, shown }));
    expect(findUndone(answered, [])).toBeUndefined();

    for (const one of answered) {
      const { name, sightings } = one.question;
      const ids = sightings.map(({ id }) => id);
      expect(findUndone(answered, [suggest(name, ...ids, "new")])).toBe(one);
    }

    // it's asked about others now, so nobody has taken anything back
    expect(findUndone(answered, [suggest("Nina", "c")])).toBeUndefined();
    expect(findUndone(answered, [suggest(null, "a", "s")])).toBeUndefined();
  });

  test("is shown with pictures of different moments", () => {
    const ids = Array.from({ length: 12 }, (_, i) => `${i}`);
    expect(choosePictures([], ids, 4)).toEqual(["0", "3", "6", "9"]);
    expect(choosePictures([], ids, 0)).toEqual([]);
    expect(choosePictures([], ["0", "1"], 4)).toEqual(["0", "1"]);
    // those on the screen stay, unless they were somebody else
    expect(choosePictures(["3", "gone", "9"], ids, 4)).toEqual([
      ...["3", "9", "0", "6"],
    ]);
    expect(choosePictures(["3", "9", "0", "6"], ids, 2)).toEqual(["3", "9"]);
  });

  test("has an address", () => {
    const nobody = { label: "person", name: "" };
    const anna = { label: "person", name: "Anna & Co" };
    const read = (link: string) => new URLSearchParams(link.split("?")[1]);
    expect(linkToGroup(nobody, "a-1")).toBe("/people?same=a-1");
    expect(readGroup(read(linkToGroup(anna, "a-1")))).toBe("a-1");
    expect(readPerson(read(linkToGroup(anna, "a-1")))).toEqual(anna);
    expect(readGroup(read(linkToPerson(anna)))).toBeNull();

    expect(readIsRecognized(read(linkToRecognized(anna)))).toBe(true);
    expect(readPerson(read(linkToRecognized(anna)))).toEqual(anna);
    expect(readIsRecognized(read(linkToPerson(anna)))).toBe(false);
    // it's always about somebody
    expect(readIsRecognized(read("/people?only=recognized"))).toBe(false);
  });
});
