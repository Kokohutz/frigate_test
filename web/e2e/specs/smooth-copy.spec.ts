/**
 * Copies of exports with 60 pictures per second, which a GPU at Modal makes: asking for
 * them, watching how far they are, and what's shown when there can't be one.
 */
import type { Page } from "@playwright/test";
import { test, expect, type FrigateApp } from "../fixtures/frigate-test";
import type { BASE_CONFIG, DeepPartial } from "../fixtures/mock-data/config";
import { viewerProfile } from "../fixtures/mock-data/profile";
import type { Export } from "../../src/types/export";
import type { SmoothCopies, SmoothCopy } from "../../src/types/modal";

const LONG_NAME =
  "Somebody with a yellow raincoat and a very large parcel at the front door";
const WAITING: SmoothCopy = {
  status: "waiting",
  problem: null,
  progress: null,
};

function makeExport(id: string, changes: Partial<Export> = {}): Export {
  return {
    ...{ id, camera: "front_door", date: 1_784_000_000, in_progress: false },
    name: LONG_NAME,
    video_path: `/media/frigate/exports/${id}.mp4`,
    thumb_path: `/media/frigate/clips/export/${id}.webp`,
    export_case_id: null,
    ...changes,
  };
}

/** Plays the part of the server that has the exports, and asks for copies. */
class CopyServer {
  available = true;
  clips: SmoothCopies["clips"] = {};
  exports = [makeExport("parcel"), makeExport("car", { name: "Car" })];
  readonly asked: string[] = [];

  async install(page: Page) {
    await page.route(/\/api\/exports(\?|$)/, (route) =>
      route.fulfill({ json: this.exports }),
    );
    await page.route(/\/api\/modal\/clips/, (route) => {
      const request = route.request();
      const id = new URL(request.url()).pathname.split("/clips/")[1];

      if (request.method() === "GET") {
        const { available, clips } = this;
        return route.fulfill({ json: { available, clips } });
      }

      this.asked.push(`${request.method()} ${id}`);

      if (request.method() === "POST") {
        this.clips = { ...this.clips, [id]: WAITING };
      } else {
        this.clips = {};
      }

      return route.fulfill({ json: { success: true } });
    });
  }
}

const MODAL = {
  modal: { enabled: true },
} as DeepPartial<typeof BASE_CONFIG>;

async function open(
  app: FrigateApp,
  server: CopyServer,
  options: Parameters<FrigateApp["installDefaults"]>[0] = {},
) {
  await app.installDefaults({ config: MODAL, ...options });
  await server.install(app.page);
  await app.goto("/export");
  await expect(app.page.getByText("Car", { exact: true })).toBeVisible();
}

const openMenu = async (page: Page, index = 0) => {
  await page.getByRole("button", { name: "Export options" }).nth(index).click();
};

/** Nothing on the first card may cover something else, or stick out. */
async function expectNoOverlap(page: Page) {
  const problems = await page.evaluate((name) => {
    const title = document.querySelector(`[title="${name}"]`)!;
    const card = title.closest(".aspect-video")!;
    const frame = card.getBoundingClientRect();
    const parts = [
      title,
      card.querySelector('[data-testid="smooth-copy"]'),
      card.querySelector("button"),
    ].filter((part) => part !== null);
    const boxes = parts.map((part) => part.getBoundingClientRect());
    return boxes.flatMap((a, i) => [
      ...(a.left < frame.left || a.right > frame.right || a.top < frame.top
        ? [`${i} sticks out`]
        : []),
      ...boxes
        .slice(i + 1)
        .filter(
          (b) =>
            a.left < b.right &&
            b.left < a.right &&
            a.top < b.bottom &&
            b.top < a.bottom,
        )
        .map((_, j) => `${i} covers ${i + 1 + j}`),
    ]);
  }, LONG_NAME);
  expect(problems).toEqual([]);
}

test.describe("Smooth copies @high @mobile", () => {
  test("ask for one and watch it", async ({ frigateApp }) => {
    const { page } = frigateApp;
    const server = new CopyServer();
    await open(frigateApp, server);
    await openMenu(page);
    await page.getByRole("menuitem", { name: "Make a 60 FPS copy" }).click();
    await expect(page.getByText("A GPU at Modal makes the copy")).toBeVisible();
    const badge = page.getByTestId("smooth-copy");
    await expect(badge).toHaveText("60 FPS copy: waiting");
    await expectNoOverlap(page);
    expect(server.asked).toEqual(["POST parcel"]);

    server.clips = { parcel: { ...WAITING, progress: 0.42 } };
    await expect(badge).toHaveText("60 FPS copy: 42%", { timeout: 15_000 });

    // it's ready, so it appears without a reload
    server.clips = {};
    server.exports = [
      makeExport("parcel_60fps", { name: `${LONG_NAME} (60 FPS)` }),
      ...server.exports,
    ];
    await expect(page.getByText(`${LONG_NAME} (60 FPS)`)).toBeVisible();
    await expect(badge).toHaveText("60 FPS");

    // neither the copy nor the original can have another one
    for (const index of [0, 1]) {
      await openMenu(page, index);
      await expect(
        page.getByRole("menuitem", { name: "Download video" }),
      ).toBeVisible();
      await expect(page.getByRole("menuitem", { name: /60 FPS/ })).toHaveCount(
        0,
      );
      await page.keyboard.press("Escape");
    }
  });

  test("take it back", async ({ frigateApp }) => {
    const { page } = frigateApp;
    const server = new CopyServer();
    server.clips = { parcel: WAITING };
    await open(frigateApp, server);
    await openMenu(page);
    await page
      .getByRole("menuitem", { name: "Cancel the 60 FPS copy" })
      .click();
    await expect(page.getByTestId("smooth-copy")).toHaveCount(0);
    expect(server.asked).toEqual(["DELETE parcel"]);
  });

  for (const [problem, text] of [
    ["too_long", "Too long for a 60 FPS copy"],
    ["unusable", "Smooth already, or unreadable"],
    ["failed", "60 FPS copy failed"],
  ] as const) {
    test(`says why there is none: ${problem}`, async ({ frigateApp }) => {
      const server = new CopyServer();
      server.clips = { parcel: { status: "failed", problem, progress: null } };
      await open(frigateApp, server);
      await expect(frigateApp.page.getByTestId("smooth-copy")).toHaveText(text);
      await expectNoOverlap(frigateApp.page);
    });
  }

  test("isn't offered without Modal, or to viewers", async ({ frigateApp }) => {
    const { page } = frigateApp;
    const server = new CopyServer();
    server.available = false;
    await open(frigateApp, server);
    await openMenu(page);
    await expect(
      page.getByRole("menuitem", { name: "Edit name" }),
    ).toBeVisible();
    await expect(page.getByRole("menuitem", { name: /60 FPS/ })).toHaveCount(0);
    await page.keyboard.press("Escape");

    server.available = true;
    await open(frigateApp, server, { profile: viewerProfile() });
    await openMenu(page);
    await expect(
      page.getByRole("menuitem", { name: "Download video" }),
    ).toBeVisible();
    await expect(page.getByRole("menuitem", { name: /60 FPS/ })).toHaveCount(0);
  });
});
