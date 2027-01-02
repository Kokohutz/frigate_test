/**
 * The page with the license plates: finding a vehicle, correcting what a plate says,
 * saying whose it is, and turning it on.
 */
import { expect, test } from "../fixtures/frigate-test";
import { BASE_CONFIG } from "../fixtures/mock-data/config";
import { viewerProfile } from "../fixtures/mock-data/profile";
import { expectKept } from "../helpers/kept";
import { MessageServer, TELEGRAM } from "../helpers/messages";
import { PeoplePage } from "../helpers/people";
import { parked, PlatesServer } from "../helpers/plates";

const ADDRESS = "/people?plates";

test.describe("The page with the license plates @high @mobile", () => {
  test("finds a vehicle by a part of its plate", async ({ frigateApp }) => {
    const people = new PeoplePage(frigateApp);
    const { page, tiles } = people;
    const server = new PlatesServer(
      parked(["ABC1234", "XYZ55/Van", "QRS7?", "ABC999"]),
    );
    await people.open(server, {}, ADDRESS);
    await expect(people.title).toHaveText("License plates");
    await expect(tiles).toHaveCount(4);
    await expect(tiles.nth(1)).toContainText("XYZ55Van");
    await expect(tiles.nth(2)).toContainText("QRS7Unclear");

    const search = page.getByLabel("Search for a plate");
    await search.pressSequentially("abc");
    await expect(tiles).toHaveCount(2);
    await expect(page).toHaveURL(/\/people\?plates=abc$/);
    // not for every letter
    expect(server.searches).not.toContain("ab");

    await search.fill("nope");
    await expect(page.getByText("No plate with NOPE")).toBeVisible();
    await page.getByRole("link", { name: "Show all" }).click();
    await expect(search).toHaveValue("");
    await expect(tiles).toHaveCount(4);

    await search.fill("55");
    await expect(tiles).toHaveCount(1);
    await people.button("Clear the search").click();
    await expect(tiles).toHaveCount(4);
    await people.button("Only unclear ones").click();
    await expect(tiles).toHaveCount(1);
  });

  test("offers messages about unknown vehicles", async ({ frigateApp }) => {
    const people = new PeoplePage(frigateApp);
    const { page } = people;
    await people.open(new PlatesServer(parked(["ABC1234"])), {}, ADDRESS);
    const messages = new MessageServer(
      { channels: TELEGRAM },
      {
        cameras: {
          front_door: { detect: { enabled: true }, plates: { enabled: true } },
        },
      },
    );
    await messages.install(page);
    await page.reload();
    await people.button("Tell me about unknown ones").click();
    await expect(people.dialog).toContainText("Unknown vehicles");
    await people.button("Save").click();
    await expect(
      page.getByRole("link", { name: "You'll be told about unknown ones" }),
    ).toBeVisible();
    expect(messages.rule).toMatchObject({
      ...{ objects: ["car"], strangers: true, names: [] },
    });
  });

  test("corrects what a plate says", async ({ frigateApp }) => {
    const people = new PeoplePage(frigateApp);
    const { page, dialog, tiles } = people;
    const server = new PlatesServer(parked(["QRS7?", "ABC1234", "MNO22"]));
    await people.open(server, {}, ADDRESS);

    await tiles.first().click();
    await people.expectOpen("car0");
    await expect(dialog.getByAltText("Picture of the plate")).toBeVisible();
    const field = dialog.getByLabel("This one is unclear. What does it say?");
    await expect(field).toHaveValue("QRS7");
    await field.fill("qrs77");
    await field.press("Enter");
    await expect(tiles.first()).toContainText("QRS77");
    await expect(field).toHaveCount(0);

    // the next one is certain, but that can still be wrong
    await dialog.getByRole("button", { name: "Older picture" }).click();
    await people.expectOpen("car1");
    await dialog.getByRole("button", { name: "Correct the plate" }).click();
    await expect(dialog.getByLabel("What the plate says")).toBeFocused();
    await dialog.getByRole("button", { name: "Nobody can read it" }).click();
    await expect(dialog).toHaveCount(0);
    await expect(tiles).toHaveCount(2);
    expect(server.corrected).toEqual([
      ["car0", "qrs77"],
      ["car1", null],
    ]);

    await page.route("**/api/plates/sightings/*", (route) =>
      route.fulfill({ status: 422, json: { success: false } }),
    );
    await tiles.first().click();
    await dialog.getByRole("button", { name: "Correct the plate" }).click();
    await dialog.getByLabel("What the plate says").fill("--");
    await dialog.getByRole("button", { name: "Save" }).first().click();
    await expect(page.getByText(/letters and digits/).first()).toBeVisible();
    await expect(dialog.getByLabel("What the plate says")).toHaveValue("--");
  });

  test("names everything with the same plate", async ({ frigateApp }) => {
    const people = new PeoplePage(frigateApp);
    const { dialog, tiles } = people;
    const server = new PlatesServer(parked(["ABC1234", "XYZ55", "ABC1234"]));
    await people.open(server, {}, ADDRESS);
    await tiles.first().click();
    await people.name.fill("Van");
    await people.name.press("Enter");
    await expect(tiles.nth(2)).toContainText("Van");
    await expect(tiles.first()).toContainText("Van");
    await expect(tiles.nth(1)).not.toContainText("Van");
    await expect(dialog).toContainText("Van");
  });

  test("asks whose the ones are that come by regularly", async ({
    frigateApp,
  }) => {
    const people = new PeoplePage(frigateApp);
    const { page } = people;
    const server = new PlatesServer(parked(["ABC1234", "XYZ55", "QRS77"]));
    server.regulars = server.vehicles.map((latest, i) => ({
      ...{ plate: latest.plate, days: 9 - i, count: 20, latest },
    }));
    await people.open(server, {}, ADDRESS);
    const section = page.getByRole("region", { name: "Whose are these?" });
    const questions = section.getByRole("listitem");
    await expect(questions).toHaveCount(3);
    await expect(questions.first()).toContainText("Here on 9 days");

    await questions
      .first()
      .getByRole("button", { name: "Give a name" })
      .click();
    await people.name.fill("Van");
    await people.name.press("Enter");
    await expect(questions).toHaveCount(2);
    await expect(people.tiles.first()).toContainText("Van");

    await questions
      .first()
      .getByRole("button", { name: "Don't ask again" })
      .click();
    await expect(questions).toHaveCount(1);
    await expectKept(page, "ignored-plates");
    await page.reload();
    await expect(questions).toHaveCount(1);
    await questions.getByRole("link").click();
    await expect(page).toHaveURL(/plates=QRS77$/);
    await expect(people.tiles).toHaveCount(1);
  });

  test("shows the plates on the page of a vehicle", async ({ frigateApp }) => {
    const people = new PeoplePage(frigateApp);
    const { page, dialog } = people;
    const server = new PlatesServer(parked(["ABC1234/Van"]));
    server.known = [
      { plate: "ABC1234", name: "Van" },
      { plate: "XYZ55", name: "Other" },
    ];
    await people.open(server, {}, "/people?name=Van&label=car");
    const plates = page.getByRole("group", { name: "License plates" });
    await expect(plates.getByRole("link")).toHaveText(["ABC1234"]);

    await plates.getByRole("button", { name: "Add a license plate" }).click();
    await dialog.getByLabel("Another license plate of Van").fill("new 1");
    await dialog.getByRole("button", { name: "Save" }).click();
    await expect(dialog).toHaveCount(0);
    await expect(plates.getByRole("link")).toHaveText(["ABC1234", "NEW 1"]);
    await plates.getByRole("button", { name: "Remove ABC1234" }).click();
    await expect(plates.getByRole("link")).toHaveText(["NEW 1"]);
    expect(server.known.map(({ plate }) => plate)).toEqual(["XYZ55", "NEW 1"]);
  });

  test("can be turned on and off", async ({ frigateApp }) => {
    const people = new PeoplePage(frigateApp);
    const { page, dialog } = people;
    const server = new PlatesServer([]);
    server.state.enabled = false;
    const labels = ["person", "bicycle", "car", "truck", "dog"];
    const models = BASE_CONFIG.models.map((model: object) => ({
      ...model,
      labelmap: Object.fromEntries(labels.entries()),
    }));
    await people.open(server, { config: { models } }, "/people");
    // it's found next to the people
    await people
      .person(frigateApp.isMobile ? "Plates" : "License plates")
      .click();
    const offer = page.getByRole("region", { name: /Let Frigate read/ });
    await expect(offer).toContainText("also lets all cameras look for cars");
    await offer.getByRole("button", { name: "Turn on" }).click();
    await expect(page.getByText("No plate was read yet")).toBeVisible();
    await expect(offer).toHaveCount(0);
    expect(server.saved[0]).toMatchObject({
      config_data: { plates: { enabled: true } },
      update_topics: expect.arrayContaining([
        "config/cameras/*/objects",
        "config/cameras/*/plates",
      ]),
    });
    const { objects } = server.saved[0].config_data as {
      objects: { track: string[] };
    };
    expect(objects.track).toEqual(["person", "car", "truck"]);

    server.vehicles = parked(["ABC1234"]);
    await people.button("Plates are read").click();
    await dialog.getByRole("switch", { name: "Read license plates" }).click();
    await dialog.getByRole("button", { name: "Delete them" }).click();
    await expect(dialog).toContainText("Delete the pictures of all plates?");
    await dialog.getByRole("button", { name: "Delete" }).click();
    await expect.poll(() => server.hasForgotten).toBe(true);
    expect(server.saved[1]).toMatchObject({
      config_data: { plates: { enabled: false } },
    });
  });

  test("says what's wrong", async ({ frigateApp }) => {
    const people = new PeoplePage(frigateApp);
    const { page } = people;
    const server = new PlatesServer(parked(["ABC1234"]));
    server.isBroken = true;
    await people.open(server, {}, ADDRESS);
    await expect(
      page.getByText("The license plates couldn't be loaded."),
    ).toBeVisible();
    server.isBroken = false;
    await people.button("Retry").click();
    await expect(people.tiles).toHaveCount(1);
  });

  test("is only for admins, and the old address leads there", async ({
    frigateApp,
  }) => {
    const people = new PeoplePage(frigateApp);
    const server = new PlatesServer(parked(["ABC1234"]));
    await people.open(server, {}, "/license-plates");
    await expect(people.title).toHaveText("License plates");
    await people.open(server, { profile: viewerProfile() }, ADDRESS);
    await expect(people.title).toHaveText("No name yet");
    await expect(
      people.person(frigateApp.isMobile ? "Plates" : "License plates"),
    ).toHaveCount(0);
  });
});
