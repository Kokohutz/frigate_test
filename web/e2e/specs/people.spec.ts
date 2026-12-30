/**
 * The page with everybody who was seen: giving names one after the other, to several at
 * once and by dragging, and what can be done about a name later.
 */
import type { Page } from "@playwright/test";
import type { DeepPartial, BASE_CONFIG } from "../fixtures/mock-data/config";
import { test, expect, type FrigateApp } from "../fixtures/frigate-test";
import { type UserProfile, viewerProfile } from "../fixtures/mock-data/profile";
import { PeopleServer, seen } from "../helpers/people";
import { makeRule } from "../../src/lib/messages/rules";
import { linkToPerson, readPerson } from "../../src/lib/people";
import { withNewName } from "../../src/lib/names";

/** One of the cameras looks for people. */
const CONFIG: DeepPartial<typeof BASE_CONFIG> = {
  cameras: { front_door: { detect: { enabled: true } } },
};

type Home = {
  config?: DeepPartial<typeof BASE_CONFIG>;
  profile?: UserProfile;
};

/** Everything that somebody can see and do there. */
class PeoplePage {
  readonly page: Page;

  constructor(private readonly app: FrigateApp) {
    this.page = app.page;
  }

  get title() {
    return this.page.getByRole("heading", { level: 2 });
  }

  get dialog() {
    return this.page.getByRole("dialog");
  }

  /** Those behind an open drawer count, too. */
  get tiles() {
    return this.page.locator('[id^="sighting-"]');
  }

  get name() {
    return this.dialog.getByLabel("New name");
  }

  tile(id: string) {
    return this.page.locator(`[id="sighting-${id}"]`).getByRole("button");
  }

  /** Somebody in the list, or in the row above the pictures on a phone. */
  person(name: string) {
    return this.page
      .getByRole("navigation", { name: "Who to show", includeHidden: true })
      .getByRole("link", { name, includeHidden: true });
  }

  button(name: string) {
    return this.page.getByRole("button", { name, exact: true });
  }

  /** The one who's shown larger. */
  async expectOpen(id: string) {
    await expect(this.dialog.locator("img").first()).toHaveAttribute(
      "src",
      new RegExp(`/${id}/thumbnail`),
    );
  }

  /** Take back what the newest message is about. */
  async undo() {
    await this.button("Undo").first().click();
  }

  /** Pick somebody with the right button, or with a long press on a phone. */
  async hold(id: string) {
    const tile = this.tile(id);

    if (this.app.isMobile) {
      await tile.dispatchEvent("touchstart");
      await expect(tile).toHaveAttribute("aria-pressed", "true");
      // the finger goes up
      await tile.dispatchEvent("click", { detail: 1 });
    } else {
      await tile.click({ button: "right" });
    }

    await expect(tile).toHaveAttribute("aria-pressed", "true");
  }

  async open(server: PeopleServer, home: Home = {}, address = "/people") {
    await this.app.installDefaults({ config: CONFIG, ...home });
    await server.install(this.page);
    await this.app.goto(address);
  }
}

test.describe("Naming people @high @mobile", () => {
  test("goes from one picture to the next", async ({ frigateApp }) => {
    const people = new PeoplePage(frigateApp);
    const { page, dialog, name } = people;
    const server = new PeopleServer(seen(["a", "b", "c", "old/Nina"]));
    await people.open(server);
    await expect(people.title).toHaveText("No name yet");
    await expect(page.getByText("3 pictures")).toBeVisible();
    await expect(people.tiles).toHaveCount(3);

    await people.tile("a").click();
    await people.expectOpen("a");

    if (!frigateApp.isMobile) {
      await expect(name).toBeFocused();
    }

    await name.fill("  Robin ");
    await name.press("Enter");
    await people.expectOpen("b");
    await expect(page.getByText("Saved: Robin").first()).toBeVisible();
    await expect(people.person("Robin")).toBeAttached();
    await expect(name).toHaveValue("");

    // somebody who's known already
    await dialog.getByRole("button", { name: /^Nina/ }).click();
    await people.expectOpen("c");
    await expect(people.tiles).toHaveCount(1);
    expect(server.given).toEqual([
      { ids: ["a"], name: "Robin" },
      { ids: ["b"], name: "Nina" },
    ]);

    // that was wrong. The message has its button although something else is open
    await people.undo();
    await expect(people.tiles).toHaveCount(2);
    await expect(dialog).toBeVisible();
    expect(server.given.at(-1)?.name).toBe("");

    // there's always one to go on with, until everybody has a name
    await people.dialog.getByRole("button", { name: "Newer picture" }).click();
    await name.fill("Sam");
    await dialog.getByRole("button", { name: "Save" }).click();
    await expect(people.tiles).toHaveCount(1);
    await name.fill("Sam");
    await dialog.getByRole("button", { name: "Save" }).click();
    await expect(dialog).toHaveCount(0);
    await expect(page.getByText("Everybody has a name")).toBeVisible();
  });

  test("can look at a picture without naming anybody", async ({
    frigateApp,
  }) => {
    const people = new PeoplePage(frigateApp);
    const { page, dialog } = people;
    await people.open(new PeopleServer(seen(["a", "b"])));
    await people.tile("a").click();
    const older = dialog.getByRole("button", { name: "Older picture" });
    const newer = dialog.getByRole("button", { name: "Newer picture" });
    await expect(newer).toHaveCount(0);
    await older.click();
    await people.expectOpen("b");
    await expect(older).toHaveCount(0);
    await page.keyboard.press("ArrowLeft");
    await people.expectOpen("a");

    await dialog.getByRole("button", { name: "Play the recording" }).click();
    await expect(dialog.locator("video")).toBeAttached();
    await dialog.getByRole("button", { name: "Back to the picture" }).click();
    await expect(dialog.locator("video")).toHaveCount(0);
    await expect(dialog.getByRole("link", { name: "History" })).toHaveAttribute(
      "href",
      /\/review\?timestamp=front_door_\d+$/,
    );
    await page.keyboard.press("Escape");
    await expect(dialog).toHaveCount(0);
  });

  test("works for several at once", async ({ frigateApp }) => {
    const people = new PeoplePage(frigateApp);
    const { page, dialog } = people;
    const server = new PeopleServer(seen(["a", "b", "c", "d", "e/Nina"]));
    await people.open(server);
    await people.button("Name several").click();
    await expect(
      page.getByText("Tap everybody who is the same person."),
    ).toBeVisible();
    await people.tile("a").click();
    await expect(people.tile("a")).toHaveAttribute("aria-pressed", "true");
    await people.tile("c").click({ modifiers: ["Shift"] });
    await expect(page.getByText("3 chosen")).toBeVisible();
    await people.tile("b").click();
    await expect(page.getByText("2 chosen")).toBeVisible();

    await people.button("Who is this?").click();
    await expect(page.getByText("2 pictures get this name.")).toBeVisible();
    await dialog.getByRole("button", { name: /^Nina/ }).click();
    await expect(people.tiles).toHaveCount(2);
    await expect(people.button("Cancel")).toHaveCount(0);
    expect(server.given).toEqual([{ ids: ["a", "c"], name: "Nina" }]);

    await people.hold("b");
    await expect(page.getByText("1 chosen")).toBeVisible();
    await people.button("Cancel").click();
    await people.tile("b").click();
    await people.expectOpen("b");
  });

  test("gets more pictures when somebody scrolls down", async ({
    frigateApp,
  }) => {
    const people = new PeoplePage(frigateApp);
    const ids = Array.from({ length: 130 }, (_, i) => `id${i}`);
    await people.open(new PeopleServer(seen(ids)));
    await expect(people.page.getByText("130 pictures")).toBeVisible();
    await expect(people.tile("id0")).toBeVisible();
    expect(await people.tiles.count()).toBeLessThan(130);
    await expect(async () => {
      await people.tiles.last().scrollIntoViewIfNeeded();
      expect(await people.tiles.count()).toBe(130);
    }).toPass();
    await people.tile("id129").click();
    await people.expectOpen("id129");
  });

  test("says so if it didn't work", async ({ frigateApp }) => {
    const people = new PeoplePage(frigateApp);
    const { page, dialog, name } = people;
    const server = new PeopleServer(seen(["a", "b"]));
    await people.open(server);
    await people.tile("a").click();
    server.isBroken = true;
    await name.fill("Robin");
    await name.press("Enter");
    await expect(
      page.getByText("The name couldn't be saved").first(),
    ).toBeVisible();
    await people.expectOpen("a");
    await expect(name).toHaveValue("Robin");
    server.isBroken = false;
    await dialog.getByRole("button", { name: "Save" }).click();
    await people.expectOpen("b");
    await expect(people.tiles).toHaveCount(1);
  });
});

test.describe("Dragging pictures @high", () => {
  test.skip(({ isMobile }) => isMobile, "phones have no list to drop them on");

  test("onto somebody gives them that name", async ({ frigateApp }) => {
    const people = new PeoplePage(frigateApp);
    const { page } = people;
    const server = new PeopleServer(
      seen(["a", "b", "c", "x/Nina", "y/Sam", "z/Rex"]).map((one) =>
        one.name === "Rex" ? { ...one, label: "dog" } : one,
      ),
    );
    await people.open(server);
    await expect(page.getByRole("heading", { level: 4 })).toHaveText([
      ...["People", "Animals"],
      "Today",
    ]);
    await people.tile("b").dragTo(people.person("Nina"));
    await expect(people.tiles).toHaveCount(2);

    // several that were chosen go along with it
    await people.tile("a").click({ modifiers: ["ControlOrMeta"] });
    await people.tile("c").click({ modifiers: ["ControlOrMeta"] });
    await people.tile("c").dragTo(people.person("Sam"));
    await expect(people.tiles).toHaveCount(0);

    // nobody becomes a dog by accident, and back to those without a name
    await people.person("Nina").click();
    await expect(people.title).toHaveText("Nina");
    await expect(people.tiles).toHaveCount(2);
    await people.tile("b").dragTo(people.person("Rex"));
    await people.tile("b").dragTo(people.person("No name yet"));
    await expect(people.tiles).toHaveCount(1);
    expect(server.given).toEqual([
      { ids: ["b"], name: "Nina" },
      { ids: ["a", "c"], name: "Sam" },
      { ids: ["b"], name: "" },
    ]);
  });
});

test.describe("Somebody with a name @high @mobile", () => {
  const RULES = {
    messages: {
      rules: [
        makeRule({ name: "Nina is home", names: ["Nina"] }),
        makeRule({ name: "Anybody" }),
      ],
    },
  };

  test("can get another one, wherever it matters", async ({ frigateApp }) => {
    const people = new PeoplePage(frigateApp);
    const { page, dialog } = people;
    const server = new PeopleServer(seen(["a/Nina", "b/Nina", "c/Sam"]));
    await people.open(server, { config: RULES }, "/people?name=Nina");
    const rules = page.waitForRequest("**/api/config/set");
    await expect(people.title).toHaveText("Nina");
    await expect(page.getByText(/2 pictures.*Last seen: Today/)).toBeVisible();

    // no spelling mistakes
    await people.button("Change the name").click();
    await expect(dialog.getByText("2 pictures are called Nina.")).toBeVisible();
    await dialog.getByLabel("Name", { exact: true }).fill("Nena");
    await dialog.getByRole("button", { name: "Save" }).click();
    await expect(people.title).toHaveText("Nena");
    await expect(page).toHaveURL(/name=Nena$/);
    const { config_data } = (await rules).postDataJSON();
    expect(config_data.messages.rules).toEqual([
      expect.objectContaining({ names: ["Nena"] }),
      expect.not.objectContaining({ names: expect.anything() }),
    ]);

    // two names for the same person
    await people.button("Change the name").click();
    await dialog.getByRole("button", { name: /^Sam/ }).click();
    await expect(dialog.getByText("Are Nena and Sam the same?")).toBeVisible();
    await dialog.getByRole("button", { name: "Cancel" }).click();
    await dialog.getByRole("button", { name: /^Sam/ }).click();
    await dialog.getByRole("button", { name: "They are the same" }).click();
    await expect(people.title).toHaveText("Sam");
    await expect(people.tiles).toHaveCount(3);
    expect(server.changes).toEqual([
      { path: "rename", label: "person", name: "Nina", new_name: "Nena" },
      { path: "rename", label: "person", name: "Nena", new_name: "Sam" },
    ]);
  });

  test("can be forgotten, after a question", async ({ frigateApp }) => {
    const people = new PeoplePage(frigateApp);
    const { page, dialog } = people;
    const server = new PeopleServer(seen(["a/Nina", "b/Sam"]));
    await people.open(server, { config: RULES }, "/people?name=Nina");
    await people.button("Change the name").click();
    await dialog.getByRole("button", { name: "Remove the name" }).click();
    await expect(dialog.getByText("Remove the name Nina?")).toBeVisible();
    await expect(dialog.getByText("1 message waits for Nina.")).toBeVisible();
    expect(server.changes).toEqual([]);
    await dialog.getByRole("button", { name: "Remove the name" }).click();
    await expect(people.title).toHaveText("No name yet");
    await expect(page).toHaveURL(/\/people$/);
    await expect(people.person("Nina")).toHaveCount(0);
    await expect(people.tiles).toHaveCount(1);
    expect(server.changes).toEqual([
      { path: "forget", label: "person", name: "Nina" },
    ]);
  });

  test("can lose a picture of somebody else, and get a better one", async ({
    frigateApp,
  }) => {
    const people = new PeoplePage(frigateApp);
    const { page, dialog } = people;
    const server = new PeopleServer(seen(["a/Nina", "b/Nina", "c/Sam"]));
    await people.open(server, {}, "/people?name=Nina");
    await people.tile("b").click();
    await expect(people.name).toHaveCount(0);
    await dialog
      .getByRole("button", { name: "Use as profile picture" })
      .click();
    await expect(page.getByText("New picture of Nina").first()).toBeVisible();
    expect(server.changes).toEqual([{ path: "picture", id: "b" }]);

    await dialog.getByRole("button", { name: "That's somebody else" }).click();
    await expect(dialog.getByRole("button", { name: /^Nina/ })).toHaveCount(0);
    await dialog.getByRole("button", { name: /^Sam/ }).click();
    await expect(dialog).toHaveCount(0);
    await expect(people.tiles).toHaveCount(1);
    expect(server.given).toEqual([{ ids: ["b"], name: "Sam" }]);
  });

  test("leads to where they went", async ({ frigateApp }) => {
    const people = new PeoplePage(frigateApp);
    await people.open(
      new PeopleServer(seen(["a/Nina"])),
      {},
      "/people?name=Nina",
    );
    await expect(
      people.page.getByRole("link", { name: "Paths" }).last(),
    ).toHaveAttribute("href", /\/paths\?.*front_door.*Nina/);
  });
});

test.describe("What else the page can show @high @mobile", () => {
  test("viewers only look", async ({ frigateApp }) => {
    const people = new PeoplePage(frigateApp);
    const { page, dialog } = people;
    await people.open(new PeopleServer(seen(["a", "b", "c/Nina"])), {
      profile: viewerProfile(),
    });
    await expect(
      page.getByText("These people have no name yet."),
    ).toBeVisible();
    await expect(people.button("Name several")).toHaveCount(0);
    await people.tile("a").click();
    await expect(dialog.getByRole("link", { name: "History" })).toBeVisible();
    await expect(people.name).toHaveCount(0);
    await page.keyboard.press("Escape");
    await people.person("Nina").click();
    await expect(people.title).toHaveText("Nina");
    await expect(people.button("Change the name")).toHaveCount(0);
    await people.tile("c").click();
    await expect(dialog.getByText("That's somebody else")).toHaveCount(0);
  });

  test("nobody was seen, or has no name, or is called that", async ({
    frigateApp,
  }) => {
    const people = new PeoplePage(frigateApp);
    const { page } = people;
    await people.open(new PeopleServer([], ["Sam"]));
    await expect(page.getByText("Everybody has a name")).toBeVisible();
    await people.person("Sam").click();
    await expect(
      page.getByText("No pictures of Sam at the moment"),
    ).toBeVisible();
    await page.goto("/people?name=Eve");
    await expect(page.getByText("Nobody is called Eve")).toBeVisible();
    await page.getByRole("link", { name: "Show all without a name" }).click();
    await expect(page.getByText("Everybody has a name")).toBeVisible();

    await new PeopleServer([]).install(page);
    await page.reload();
    await expect(page.getByText("Nobody was seen yet")).toBeVisible();
  });

  test("no camera looks for people", async ({ frigateApp }) => {
    const people = new PeoplePage(frigateApp);
    const off = { detect: { enabled: false } };
    await people.open(new PeopleServer([]), {
      config: { cameras: { front_door: off, backyard: off, garage: off } },
    });
    await expect(
      people.page.getByText("No camera looks for people"),
    ).toBeVisible();
    await expect(
      people.page.getByRole("link", { name: "Turn it on" }),
    ).toHaveAttribute("href", /\/settings\?page=cameraDetect$/);
  });

  test.describe("without an answer", () => {
    test.use({ expectedErrors: [/500|Internal Server Error/] });

    test("it can be asked again", async ({ frigateApp }) => {
      const people = new PeoplePage(frigateApp);
      const { page } = people;
      const server = new PeopleServer(seen(["a", "b/Nina"]));
      server.isBroken = true;
      await people.open(server);
      await expect(
        page.getByText("The pictures couldn't be loaded."),
      ).toBeVisible();
      await expect(
        page.getByText("The names couldn't be loaded."),
      ).toBeVisible();
      server.isBroken = false;
      await people.button("Retry").first().click();
      await expect(people.person("Nina")).toBeVisible();
      await people.button("Retry").click();
      await expect(people.tiles).toHaveCount(1);
    });
  });
});

test.describe("The page fits @high @mobile", () => {
  const SIZES = [
    { width: 320, height: 568 },
    { width: 390, height: 844 },
    { width: 844, height: 390 },
    { width: 820, height: 1180 },
    { width: 1280, height: 800 },
  ];

  for (const size of SIZES) {
    test(`on ${size.width} × ${size.height}`, async ({ frigateApp }) => {
      const people = new PeoplePage(frigateApp);
      const { page, dialog, name } = people;
      await page.setViewportSize(size);
      const ids = Array.from({ length: 40 }, (_, i) => `id${i}`);
      const known = Array.from(
        { length: 12 },
        (_, i) => `known${i}/Somebody with a rather long name ${i}`,
      );
      await people.open(new PeopleServer(seen([...ids, ...known])));
      await expect(people.tile("id2")).toBeVisible();
      const isWithin = () =>
        page.evaluate(
          () => document.documentElement.scrollWidth <= window.innerWidth,
        );
      expect(await isWithin()).toBe(true);

      // somebody can see who it is while they type in the name
      await people.tile("id2").click();
      await expect(name).toBeInViewport({ ratio: 1 });
      await expect(dialog.locator("img").first()).toBeInViewport({ ratio: 1 });
      expect(await isWithin()).toBe(true);
      expect(
        await dialog.evaluate((dialog) =>
          [...dialog.querySelectorAll("button, input, img, a")].every(
            (part) => {
              const { left, right } = part.getBoundingClientRect();
              return left >= 0 && right <= window.innerWidth;
            },
          ),
        ),
      ).toBe(true);
    });
  }
});

test.describe("Hints that there are names @high @mobile", () => {
  test("on the review, until somebody has one", async ({ frigateApp }) => {
    const people = new PeoplePage(frigateApp);
    const { page } = people;
    await people.open(new PeopleServer(seen(["a", "b"])), {}, "/review");
    const link = page.getByRole("link", { name: "Name people" });
    await link.click();
    await expect(people.title).toHaveText("No name yet");
    await people.tile("a").click();
    await people.name.fill("Robin");
    await people.name.press("Enter");
    await people.expectOpen("b");
    await page.goBack();
    await expect(page.locator(".review-item").first()).toBeVisible();
    await expect(link).toHaveCount(0);
  });

  test("not again for those who know", async ({ frigateApp }) => {
    const people = new PeoplePage(frigateApp);
    const { page } = people;
    await people.open(new PeopleServer(seen(["a"])), {}, "/review");
    const link = page.getByRole("link", { name: "Name people" });
    await expect(link).toBeVisible();
    await people.button("Don't show this again").click();
    await expect(link).toHaveCount(0);
    const asked = page.waitForResponse("**/api/review?**");
    await page.reload();
    await asked;
    await expect(page.locator(".review-item").first()).toBeVisible();
    await expect(link).toHaveCount(0);
  });

  test("not for viewers, who can't give any", async ({ frigateApp }) => {
    const people = new PeoplePage(frigateApp);
    await people.open(
      new PeopleServer(seen(["a"])),
      { profile: viewerProfile() },
      "/review",
    );
    await expect(people.page.locator(".review-item").first()).toBeVisible();
    await expect(
      people.page.getByRole("link", { name: "Name people" }),
    ).toHaveCount(0);
  });
});

test.describe("Somebody's address and rules @high", () => {
  test("a name can be a person and an animal", () => {
    const read = (link: string) =>
      readPerson(new URL(link, "http://frigate").searchParams);
    expect(linkToPerson(null)).toBe("/people");
    expect(read("/people")).toEqual({ label: "person", name: "" });
    expect(linkToPerson({ label: "person", name: "Jo & Al" })).toBe(
      "/people?name=Jo+%26+Al",
    );

    for (const who of [
      { label: "person", name: "Jo & Al" },
      { label: "cat", name: "Rex?" },
    ]) {
      expect(read(linkToPerson(who))).toEqual(who);
    }

    // without a name, it's always about people
    expect(read("/people?label=cat").label).toBe("person");
  });

  test("a rule knows the new name, and each of them once", () => {
    const rule = makeRule({ names: ["nina", "Sam"] });
    expect(withNewName(rule, "Nina", "Nena").names).toEqual(["Nena", "Sam"]);
    expect(withNewName(rule, "Nina", "Sam").names).toEqual(["Sam"]);
    expect(withNewName(rule, "Eve", "Sam")).toBe(rule);
  });
});
