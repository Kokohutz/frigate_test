/**
 * The settings by topic: the menu, the search in plain words, and the switch
 * between all cameras and a single one.
 */

import { readFileSync } from "node:fs";
import { test, expect } from "../../fixtures/frigate-test";
import { viewerProfile } from "../../fixtures/mock-data/profile";
import type { Page } from "@playwright/test";

const menu = (page: Page) =>
  page.getByRole("navigation", { name: "Settings", exact: true });
const search = (page: Page) =>
  page.getByRole("textbox", { name: "Find a setting" });
const results = (page: Page) =>
  page.getByRole("list", { name: "Settings that fit" }).getByRole("button");

const TOPICS = [
  "Cameras",
  "Detection",
  "Recording",
  "Alerts",
  "People and access",
  "System",
  "Advanced",
];

test.describe("Settings by topic @medium @mobile", () => {
  test("lists the topics, and opens a page from them", async ({
    frigateApp,
  }) => {
    const { page } = frigateApp;
    await frigateApp.goto("/settings");

    for (const topic of TOPICS) {
      await expect(
        menu(page)
          .locator("[aria-expanded]")
          .filter({ hasText: new RegExp(`^${topic}`) }),
      ).toBeVisible();
    }
    await menu(page)
      .getByRole("button", { name: /^Recording/ })
      .click();
    await menu(page).getByRole("button", { name: "What to keep" }).click();

    await expect(
      page.getByRole("heading", { name: "What to keep" }),
    ).toBeVisible();
    await expect(
      page.getByRole("radio", { name: "All cameras" }),
    ).toBeChecked();
  });

  test("switches between all cameras and one, and remembers that", async ({
    frigateApp,
  }) => {
    const { page } = frigateApp;
    await frigateApp.goto("/settings?page=globalRecording");

    const select = page.getByRole("button", { name: "Select a camera" });
    await expect(select).toHaveCount(0);
    await page.getByRole("radio", { name: "One camera" }).click();
    await expect(select).toBeVisible();

    // the second disk is for all cameras, so there's nothing to switch
    await page.getByRole("radio", { name: "Second disk" }).click();
    await expect(page.getByRole("radio", { name: "One camera" })).toHaveCount(
      0,
    );

    if (frigateApp.isMobile) {
      await page.getByRole("button", { name: "Go back" }).click();
      await menu(page)
        .getByRole("button", { name: /^Recording/ })
        .click();
    }
    await menu(page).getByRole("button", { name: "Snapshots" }).click();
    await expect(page.getByRole("radio", { name: "One camera" })).toBeChecked();
    await expect(select).toBeVisible();
  });

  test("finds settings by plain words", async ({ frigateApp }) => {
    const { page } = frigateApp;
    await frigateApp.goto("/settings");

    const first: [string, RegExp][] = [
      ["how do I keep videos longer", /^What to keep/],
      ["telegram", /^Messages/],
      ["add my tapo", /^Add or change cameras/],
      ["passwrod", /^(Rules|Signing in|Add or change)/],
      ["license plate", /^License plates/],
      ["parcel", /^Packages/],
      ["somebody stole my delivery", /^Packages/],
      ["60 fps", /^60 FPS/],
      ["kaggle", /^Second look/],
      ["motion tuner", /^Try it out/],
      ["ignore the tree", /^Zones and masks/],
      ["ipsec", /^Cameras behind a VPN/],
      ["credits", /^Modal/],
      ["dark mode", /^Look of the app/],
      // what the pages were called before
      ["ffmpeg", /^Streams/],
      ["semantic search", /^Search/],
    ];
    for (const [words, name] of first) {
      await search(page).fill(words);
      await expect(results(page).first(), words).toHaveText(name);
    }

    await search(page).fill("xyzzy");
    await expect(page.getByText("Nothing found")).toBeVisible();

    await search(page).fill("telegram");
    await search(page).press("Enter");
    await expect(page.getByRole("heading", { name: "Tell me" })).toBeVisible();
    await expect(page.getByRole("radio", { name: "Messages" })).toBeChecked();
  });

  test("a result opens what is folded on a page", async ({ frigateApp }) => {
    const { page } = frigateApp;
    await frigateApp.installDefaults({
      configSchema: JSON.parse(
        readFileSync("e2e/fixtures/mock-data/config-schema.json", "utf-8"),
      ),
    });
    await frigateApp.goto("/settings");
    await search(page).fill("kaggle");
    await search(page).press("Enter");
    await expect(
      page.getByRole("switch", { name: "Take a second look" }),
    ).toBeVisible();
  });

  test("addresses of pages that are gone lead to the new ones", async ({
    frigateApp,
  }) => {
    const { page } = frigateApp;
    for (const [old, title] of [
      ["systemBrowserDetection", "Who does the AI"],
      ["systemSecondLook", "Who does the AI"],
      ["modelConverter", "Model library"],
      ["systemSmoothVideo", "Who does the AI"],
      ["motionTuner&camera=front_door", "Motion"],
    ]) {
      await frigateApp.goto(`/settings?page=${old}`);
      await expect(
        page.getByRole("heading", { name: title, exact: true }),
      ).toBeVisible();
    }
    await expect(page.getByRole("radio", { name: "One camera" })).toBeChecked();
  });

  test("says what the processor can't run", async ({ frigateApp }) => {
    const { page } = frigateApp;
    await frigateApp.installDefaults({
      processor: { missing: ["avx", "avx2"] },
    });
    await frigateApp.goto("/settings");
    await menu(page)
      .getByRole("button", { name: /^Detection/ })
      .click();

    const ownKinds = menu(page).getByRole("button", {
      name: /^Your own kinds/,
    });
    await expect(ownKinds).toContainText("Not on this processor");
    // other devices do these, so that's only about one part of them
    const plates = menu(page).getByRole("button", { name: /^License plates/ });
    const people = menu(page).getByRole("button", {
      name: /^Recognize people/,
    });
    const wordSearch = menu(page).getByRole("button", {
      name: /^Search by words/,
    });

    for (const entry of [plates, people, wordSearch]) {
      await expect(entry).toBeVisible();
      await expect(entry).not.toContainText("Not on this processor");
    }

    await people.click();
    await expect(
      page.getByRole("switch", { name: "Recognize people" }),
    ).toBeVisible();
    await expect(page.getByText("It needs AVX and AVX2")).toHaveCount(0);
    await page.getByRole("radio", { name: "The server itself" }).click();
    await expect(page.getByText("It needs AVX and AVX2")).toBeVisible();
  });

  test("viewers see their two pages, and no search", async ({ frigateApp }) => {
    const { page } = frigateApp;
    await frigateApp.installDefaults({ profile: viewerProfile() });
    await frigateApp.goto("/settings");

    await expect(
      menu(page).getByRole("button", { name: /^Alerts/ }),
    ).toBeVisible();
    await expect(
      menu(page).getByRole("button", { name: /^Cameras/ }),
    ).toHaveCount(0);
    await expect(search(page)).toHaveCount(0);
  });
});
