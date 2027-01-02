/**
 * The guides: pages of the documentation about what this version adds, which are
 * shown in the app because the website of Frigate's documentation doesn't have
 * them.
 */

import { readdirSync, readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import type { Page } from "@playwright/test";
import { test, expect } from "../fixtures/frigate-test";
import { FakeLibrary } from "../helpers/model-library";
import { viewerProfile } from "../fixtures/mock-data/profile";
import { parseGuide } from "../../src/lib/guides/parse";

const DOCS = fileURLToPath(new URL("../../../docs/docs", import.meta.url));
const SCHEMA = fileURLToPath(
  new URL("../fixtures/mock-data/config-schema.json", import.meta.url),
);

const GUIDES = [
  { slug: "camera-blocks", title: "What cameras do" },
  { slug: "auto-view", title: "Auto view" },
  { slug: "zoom", title: "Zoom" },
  { slug: "people", title: "People" },
  { slug: "plates", title: "License plates" },
  { slug: "packages", title: "Packages" },
  { slug: "search", title: "Search by words" },
  { slug: "paths", title: "Paths" },
  { slug: "sounds", title: "Sounds" },
  { slug: "unusual", title: "Unusual activity" },
  { slug: "messages", title: "Messages" },
  { slug: "local-mode", title: "Local mode" },
  { slug: "viewing-devices", title: "Viewing devices and second look" },
  { slug: "smooth-motion", title: "Smooth motion" },
  { slug: "modal", title: "GPUs at Modal" },
  { slug: "model-library", title: "Model library" },
  { slug: "cpu-saver", title: "CPU saver" },
  { slug: "storage-location", title: "Where footage is saved" },
  { slug: "second-disk", title: "Second disk" },
  { slug: "vpn", title: "Remote cameras over VPN" },
  { slug: "assistants", title: "Assistants" },
  { slug: "home-assistant", title: "Home Assistant" },
  { slug: "ai-providers", title: "AI providers" },
  { slug: "account-pools", title: "Account pools" },
  { slug: "ai-agents", title: "AI agents (MCP)" },
];

function titleOf(page: Page, title: string) {
  return page.getByRole("heading", { level: 1, name: title, exact: true });
}

/** Every address that the open guide links to, without duplicates. */
function linksOf(page: Page) {
  return page
    .locator("article a")
    .evaluateAll((links) => [
      ...new Set(links.map((link) => (link as HTMLAnchorElement).href)),
    ]);
}

test("the image build gets every page that the app shows", () => {
  const web = new URL("../../", import.meta.url);
  const pagesIn = (file: string, pattern: RegExp) =>
    [...readFileSync(new URL(file, web), "utf8").matchAll(pattern)]
      .map(([, page]) => page)
      .sort();
  const shown = pagesIn("src/lib/guides/sources.ts", /@docs\/(.+\.md)\?raw/g);
  expect(shown).toHaveLength(GUIDES.length);
  // the rest of the documentation is left out of it
  expect(pagesIn("../.dockerignore", /^!docs\/docs\/(.+\.md)$/gm)).toEqual(
    shown,
  );
});

test.describe("Guides — texts @high @mobile", () => {
  for (const { slug, title } of GUIDES) {
    test(`"${title}" is shown completely`, async ({ frigateApp }) => {
      const { page } = frigateApp;
      await frigateApp.goto(`/guides/${slug}`);
      await expect(titleOf(page, title)).toBeVisible();
      await expect(page).toHaveTitle(`${title} - Frigate`);

      const article = page.locator("article");
      await expect(article.locator("h2").first()).toBeVisible();
      // what only the website of the documentation understands
      await expect(article).not.toContainText(
        /:::|\{#|<\/?[A-Z]\w+|import \w+ from ["']/,
      );
      // nothing but tables and code may be wider than the screen
      expect(
        await article.evaluate((element) => {
          const { right } = element.getBoundingClientRect();
          return right <= window.innerWidth;
        }),
      ).toBe(true);
    });

    test(`the links of "${title}" lead somewhere`, async ({ frigateApp }) => {
      const { page } = frigateApp;
      await frigateApp.goto(`/guides/${slug}`);
      await expect(page.locator("article h2").first()).toBeVisible();

      // paths through the menus are links because these pages are there
      await expect(page.locator("article span[data-menu-path]")).toHaveCount(0);

      const own = new URL(page.url());
      const ids = await page
        .locator("article [id]")
        .evaluateAll((elements) => elements.map((element) => element.id));
      for (const link of await linksOf(page)) {
        const { origin, host, pathname, hash } = new URL(link);
        if (origin === own.origin && pathname === own.pathname && hash) {
          expect(ids, link).toContain(hash.slice(1));
        } else if (origin === own.origin && pathname.startsWith("/guides/")) {
          expect(
            GUIDES.map((guide) => `/guides/${guide.slug}`),
            link,
          ).toContain(pathname);
        } else if (host === "docs.frigate.video") {
          // there, addresses are made of the folder and the id of a page
          const [, folder, id] = pathname.match(/^\/(.+)\/([^/]+)$/) ?? [];
          const source = readdirSync(`${DOCS}/${folder}`)
            .filter((file) => file.endsWith(".md"))
            .map((file) => readFileSync(`${DOCS}/${folder}/${file}`, "utf8"))
            .find((text) => new RegExp(`^id: ${id}$`, "m").test(text));
          expect(source, link).toBeDefined();
          expect(
            ["", ...parseGuide(source!).headings.map(({ id }) => `#${id}`)],
            link,
          ).toContain(hash);
        }
      }
    });
  }
});

test.describe("Guides — finding the way @high @mobile", () => {
  test("the help menu has the list of guides", async ({ frigateApp }) => {
    const { page } = frigateApp;
    await frigateApp.goto("/");
    await page.getByRole("button", { name: "Settings", exact: true }).click();
    await page.getByText("Guides", { exact: true }).click();

    await expect(page).toHaveURL(/\/guides$/);
    const guides = page.locator("#pageRoot").getByRole("listitem");
    await expect(guides).toHaveCount(GUIDES.length);
    for (const [i, { title }] of GUIDES.entries()) {
      await expect(guides.nth(i)).toContainText(title);
    }

    await guides.filter({ hasText: "WireGuard" }).getByRole("link").click();
    await expect(titleOf(page, "Remote cameras over VPN")).toBeVisible();
  });

  test("a guide leads to another one", async ({ frigateApp }) => {
    const { page } = frigateApp;
    await frigateApp.goto("/guides/viewing-devices");
    await page
      .locator("article")
      .getByRole("link", { name: "CPU saver" })
      .click();

    await expect(page).toHaveURL(/\/guides\/cpu-saver$/);
    await expect(titleOf(page, "CPU saver")).toBeInViewport();
  });

  test("a path through the menus opens the page", async ({ frigateApp }) => {
    const { page } = frigateApp;
    await frigateApp.goto("/guides/viewing-devices");
    await page
      .getByRole("link", { name: "System › Detection" })
      .first()
      .click();

    await expect(page).toHaveURL(/\/system#detection$/);
  });

  for (const { address, part, title } of [
    {
      address: "viewing-devices#kaggle",
      part: "Kaggle",
      title: "Viewing devices and second look",
    },
    // it has a shorter name in links than its text
    {
      address: "people#recognize",
      part: "Let Frigate recognize people",
      title: "People",
    },
  ]) {
    test(`a link to "${part}" shows this part of a guide`, async ({
      frigateApp,
    }) => {
      const { page } = frigateApp;
      await frigateApp.goto(`/guides/${address}`);

      const heading = page.getByRole("heading", { name: part, exact: true });
      await expect(heading).toBeInViewport();
      await expect(heading).toBeFocused();
      await expect(titleOf(page, title)).not.toBeInViewport();
    });
  }

  test("a link still shows its part if the font comes late", async ({
    frigateApp,
  }) => {
    const { page } = frigateApp;
    let deliver = () => {};
    const isHere = new Promise<void>((resolve) => (deliver = resolve));
    await page.route("**/*.woff2", async (route) => {
      await isHere;
      await route.fallback();
    });
    await frigateApp.goto("/guides/viewing-devices#kaggle");
    const heading = page.getByRole("heading", { name: "Kaggle", exact: true });
    await expect(heading).toBeInViewport();
    const before = await page.locator("article").boundingBox();

    deliver();
    await expect
      .poll(async () => (await page.locator("article").boundingBox())?.height)
      .not.toBe(before!.height);
    const top = () =>
      heading.evaluate((element) => element.getBoundingClientRect().top);
    await expect.poll(top).toBeGreaterThanOrEqual(0);
    await expect.poll(top).toBeLessThan(60);
  });

  test("the settings lead to their guide", async ({ frigateApp }) => {
    const { page, isMobile } = frigateApp;
    test.skip(isMobile, "Phones show the same links below the menu");
    // it opens more than a dozen pages
    test.slow();
    await frigateApp.installDefaults({
      configSchema: JSON.parse(readFileSync(SCHEMA, "utf8")),
    });
    for (const [view, guide] of [
      ["vpnTunnels", "vpn"],
      ["assistants", "assistants"],
      ["mcpServer", "ai-agents"],
      ["systemBrowserDetection", "viewing-devices"],
      ["systemSecondLook", "viewing-devices#second-look"],
      ["systemModal", "modal"],
      ["integrationGenerativeAi", "ai-providers"],
      ["globalDetect", "cpu-saver"],
      ["globalSecondDisk", "second-disk"],
      ["localMode", "local-mode"],
      ["messages", "messages"],
      ["homeAssistant", "home-assistant"],
    ]) {
      await frigateApp.goto(`/settings?page=${view}`);
      await expect(
        page.locator(`a[href$="/guides/${guide}"]`).first(),
      ).toBeVisible();
    }

    // this one says nothing without a server that answers
    await new FakeLibrary().open(frigateApp);
    await expect(
      page.locator('a[href$="/guides/model-library"]').first(),
    ).toBeVisible();
  });

  test("an unknown guide leads to the list", async ({ frigateApp }) => {
    await frigateApp.goto("/guides/something-else");
    await expect(frigateApp.page).toHaveURL(/\/guides$/);
  });

  test("viewers can read them, without links to pages of admins", async ({
    frigateApp,
  }) => {
    const { page } = frigateApp;
    await frigateApp.installDefaults({ profile: viewerProfile() });
    await frigateApp.goto("/guides/vpn");

    await expect(titleOf(page, "Remote cameras over VPN")).toBeVisible();
    await expect(
      page.getByText("Settings › Cameras › Cameras behind a VPN").first(),
    ).toBeVisible();
    await expect(page.locator("article a[data-menu-path]")).toHaveCount(0);
  });
});

test.describe("Guides — reading @medium @mobile", () => {
  test("the way to change settings is remembered", async ({ frigateApp }) => {
    const { page } = frigateApp;
    await frigateApp.goto("/guides/viewing-devices");
    await page.getByRole("tab", { name: "YAML" }).first().click();
    const selected = page.getByRole("tab", { name: "YAML", selected: true });
    await expect(selected).toHaveCount(3);

    await frigateApp.goto("/guides/cpu-saver");
    await expect(selected).toHaveCount(1);
    await expect(page.getByText("cpu_saver:", { exact: false })).toBeVisible();
  });

  test("phones open the parts of the page from a list", async ({
    frigateApp,
  }) => {
    const { page, isMobile } = frigateApp;
    test.skip(!isMobile, "Computers show the list all the time");
    await frigateApp.goto("/guides/assistants");
    const toggle = page.getByRole("button", { name: "On this page" });
    await toggle.click();
    await page
      .getByRole("navigation", { name: "On this page" })
      .getByRole("link", { name: "Where messages go" })
      .click();

    await expect(toggle).toHaveAttribute("aria-expanded", "false");
    await expect(
      page.getByRole("heading", { name: "Where messages go" }),
    ).toBeInViewport();
  });

  test("the part that is being read is marked", async ({ frigateApp }) => {
    const { page, isMobile } = frigateApp;
    test.skip(isMobile, "Phones only show the list when it is opened");
    await frigateApp.goto("/guides/vpn");
    const current = page.locator("aside [aria-current=true]");
    await expect(current).toHaveCount(0);

    await page
      .getByRole("heading", { name: "Adding a tunnel" })
      .evaluate((heading) => heading.scrollIntoView());
    await expect(current).toHaveText("Adding a tunnel");
    // the last part is too short to get to the top
    await page
      .locator("article")
      .evaluate((article) => article.scrollIntoView({ block: "end" }));
    await expect(current).toHaveText("Troubleshooting");

    // what was selected is marked, even if it can't get to the top either
    await page
      .locator("aside")
      .getByRole("link", { name: "Security", exact: true })
      .click();
    await expect(current).toHaveText("Security");
  });
});
