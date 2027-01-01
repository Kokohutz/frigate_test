/** What could be heard is in the details beside a recording, where it belongs in time. */
import { expect, test } from "../fixtures/frigate-test";
import { START } from "../helpers/recording";
import { type HeardSound, openDetails } from "../helpers/recording-details";

const SEEN = [
  { second: 2, class_type: "visible", box: [0.1, 0.5, 0.1, 0.4] },
  { second: 25, class_type: "stationary", box: [0.6, 0.5, 0.1, 0.4] },
];

test.describe("Sounds in the details beside a recording @high @mobile", () => {
  test("are in the order of their time, and take one there", async ({
    frigateApp,
  }) => {
    const { page } = frigateApp;
    const walk = await openDetails(frigateApp, {
      timeline: SEEN,
      sounds: [
        { label: "siren", during: [28, 30] },
        { label: "bark", during: [12, 14] },
        // it has been going on for a while
        { label: "fire_alarm", during: [-60, 3] },
        // these have nothing to do with it
        { label: "bark", during: [-30, -20] },
        { label: "bark", during: [50, 55] },
        // somebody has deleted its event
        { label: "crying" },
      ],
    });
    const item = page.locator("[data-review-id]");
    await expect(item).toContainText(
      "1 object • Siren, Barking Dog, Smoke Alarm, and Crying Baby • 40s",
    );
    await expect(item).toHaveText(
      /40s.*Smoke Alarm heard.*Person detected.*Barking Dog heard.*Siren heard.*Crying Baby$/,
    );

    for (const name of ["Smoke Alarm", "Barking Dog", "Siren", "Crying Baby"]) {
      await expect(item.getByText(name, { exact: true })).toHaveCount(1);
    }

    await item.getByText("Siren heard").click();
    await expect.poll(() => walk.second()).toBeGreaterThanOrEqual(27.9);

    // sounds don't take any path through the picture
    const menus = item.locator("button[aria-haspopup=menu]");
    await menus.nth(0).click();
    await expect(page.getByText("View in Explore")).toBeVisible();
    await expect(page.getByText("Show object path")).toHaveCount(0);
    await page.keyboard.press("Escape");
    await menus.nth(1).click();
    await expect(page.getByText("Show object path")).toBeVisible();
  });

  test("don't need anybody to be seen", async ({ frigateApp }) => {
    await openDetails(frigateApp, {
      sounds: [{ label: "shatter", during: [5, 6] }],
      isSeen: false,
    });
    const item = frigateApp.page.locator("[data-review-id]");
    await expect(item).toHaveText(/Breaking Glass • 40s.*Breaking Glass heard/);
    await expect(item).not.toContainText("object");
  });

  test("get their time as soon as they are saved", async ({ frigateApp }) => {
    const { page } = frigateApp;
    await page.clock.install();
    const sounds: HeardSound[] = [{ label: "bark" }];
    await openDetails(frigateApp, { sounds, isOngoing: true });
    const item = page.locator("[data-review-id]");
    await expect(item.getByText("Barking Dog", { exact: true })).toBeVisible();
    await expect(item.getByText("Barking Dog heard")).toHaveCount(0);

    sounds[0].during = [5, 6];
    await page.clock.runFor(10_000);
    await expect(item.getByText("Barking Dog heard")).toBeVisible();
  });

  test("can be found from Explore", async ({ frigateApp }) => {
    const { page } = frigateApp;
    const sound = {
      ...{ id: "sound", label: "bark", sub_label: null, zones: [] },
      ...{ camera: "front_door", start_time: START + 5, end_time: START + 6 },
      ...{ has_clip: true, has_snapshot: true },
      data: { type: "audio", score: 0.9, top_score: 0.9 },
    };
    await frigateApp.installDefaults({ events: [sound] });
    await page.route("**/api/review/event/sound", (route) =>
      route.fulfill({ json: { id: "item", camera: "front_door" } }),
    );
    await frigateApp.goto("/explore?labels=bark");
    await page.locator("[data-start]").first().click();
    await page.locator("button[aria-haspopup=menu]").last().click();
    await page.getByText("View in History").click();
    await expect(page).toHaveURL(/review\?id=item/);
  });
});
