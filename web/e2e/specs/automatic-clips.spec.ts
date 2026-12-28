/**
 * The clips that rules save by themselves -- HIGH tier.
 *
 * They have a case of their own among the exports, the only one in which Frigate deletes
 * something. Whatever somebody takes out of it stays.
 */
import type { Page } from "@playwright/test";
import { test, expect, type FrigateApp } from "../fixtures/frigate-test";
import type { BASE_CONFIG, DeepPartial } from "../fixtures/mock-data/config";
import { viewerProfile, type UserProfile } from "../fixtures/mock-data/profile";
import type { Export, ExportCase } from "../../src/types/export";

const HOUR = 3600;

/** A Thursday, at 14:00 in Berlin. */
const NOW = Date.UTC(2026, 6, 16, 12) / 1000;

const FOLDER: ExportCase = {
  ...{ id: "automatic_clips", name: "Automatic clips", description: "" },
  ...{ created_at: NOW - 100 * HOUR, updated_at: NOW - 100 * HOUR },
};

const BREAK_IN: ExportCase = {
  ...{ id: "case-1", name: "Break-in", description: "" },
  ...{ created_at: NOW - HOUR, updated_at: NOW - HOUR },
};

/** A clip that starts some seconds ago. */
function clip(age: number, changes: Partial<Export> = {}): Export {
  const id = `front_door_${age}`;

  return {
    ...{ id, camera: "front_door", date: NOW - age, in_progress: false },
    name: "Person at Front Door, Jul 16 13:00",
    video_path: `/media/frigate/exports/${id}.mp4`,
    thumb_path: `/media/frigate/clips/export/${id}.webp`,
    export_case_id: FOLDER.id,
    ...changes,
  };
}

const NEWEST = clip(100, { name: "Car (B AB 123) at Backyard, Jul 16 13:58" });

const CLIPS = [NEWEST, clip(HOUR), clip(30 * HOUR), clip(31 * HOUR)];

/** Saved by somebody, and not by a rule. */
const OWN = clip(3 * HOUR, { name: "Parcel", export_case_id: null });

type Changes = {
  ids?: string[];
  export_case_id?: string | null;
  name?: string;
};

/** Plays the part of the server that has the exports. */
class ExportServer {
  cases = [BREAK_IN, FOLDER];
  /** Everything that it was asked to change. */
  readonly asked: { path: string; body: Changes | null }[] = [];
  isBroken = false;

  constructor(public exports: Export[] = [...CLIPS, OWN]) {}

  async install(page: Page) {
    await page.route(/\/api\/(exports?|cases)(\/|\?|$)/, async (route) => {
      const request = route.request();
      const path = new URL(request.url()).pathname.replace("/api/", "");

      if (request.method() === "GET") {
        const json = path === "cases" ? this.cases : this.exports;
        await route.fulfill({ json });
        return;
      }

      const body = request.postDataJSON() as Changes | null;
      this.asked.push({ path: `${request.method()} ${path}`, body });

      if (this.isBroken) {
        const json = { success: false, message: "The disk is full" };
        await route.fulfill({ status: 500, json });
        return;
      }

      const renamed = path.match(/^export\/(.*)\/rename$/)?.[1];
      const taken = renamed ? [renamed] : (body?.ids ?? []);
      this.exports = this.exports.map((exp) =>
        taken.includes(exp.id)
          ? {
              ...{ ...exp, export_case_id: body?.export_case_id ?? null },
              name: body?.name ?? exp.name,
            }
          : exp,
      );
      await route.fulfill({ json: { success: true } });
    });
  }
}

type Limits = { enabled?: boolean; max_gb?: number; keep_days?: number | null };

type OpenOptions = {
  server?: ExportServer;
  limits?: Limits;
  profile?: UserProfile;
  path?: string;
};

class ClipsPage {
  constructor(
    readonly app: FrigateApp,
    readonly server: ExportServer,
  ) {}

  get page() {
    return this.app.page;
  }

  heading(name: string) {
    return this.page.getByRole("heading", { name, exact: true });
  }

  button(name: string) {
    return this.page.getByRole("button", { name, exact: true });
  }

  /** The cards, by what's on them. */
  card(text: string | RegExp) {
    return this.page.locator(".aspect-video", { hasText: text });
  }

  toast(text: string) {
    return this.page.locator("[data-sonner-toast]", { hasText: text });
  }

  /** Mark the first of several clips. */
  async startToSelect(text: string) {
    const card = this.card(text);

    if (this.app.isMobile) {
      // a finger that stays there for a while
      await card.dispatchEvent("touchstart");
      await expect(this.page.getByText("1 selected")).toBeVisible();
      await card.dispatchEvent("touchend");
    } else {
      await card.click({ button: "right" });
      await expect(this.page.getByText("1 selected")).toBeVisible();
    }
  }
}

async function open(
  app: FrigateApp,
  { server = new ExportServer(), limits, profile, path }: OpenOptions = {},
) {
  await app.page.clock.setFixedTime(NOW * 1000);
  const config = {
    ui: { time_format: "24hour" },
    assistants: { enabled: true, auto_clips: { enabled: true, ...limits } },
  } as DeepPartial<typeof BASE_CONFIG>;
  await app.installDefaults({ config, profile });
  await server.install(app.page);
  await app.goto(path ?? `/export?caseId=${FOLDER.id}`);
  return new ClipsPage(app, server);
}

/** How many of the clips lie on top of others. */
async function covered(page: Page) {
  return page.locator(".aspect-video.relative").evaluateAll((cards) => {
    const boxes = cards.map((card) => card.getBoundingClientRect());

    return boxes.filter((a, i) =>
      boxes
        .slice(i + 1)
        .some(
          (b) =>
            a.left < b.right - 1 &&
            b.left < a.right - 1 &&
            a.top < b.bottom - 1 &&
            b.top < a.bottom - 1,
        ),
    ).length;
  });
}

test.use({ timezoneId: "Europe/Berlin" });

test.describe("The folder for automatic clips @high @mobile", () => {
  test("is the first one, and groups the clips by day", async ({
    frigateApp,
  }) => {
    const clips = await open(frigateApp, { path: "/export" });
    await expect(clips.card(/./)).toHaveText([
      /Automatic clips/,
      /Break-in/,
      /Parcel/,
    ]);

    await clips.card("Automatic clips").click();
    await expect(clips.heading("Automatic clips")).toBeVisible();
    await expect(clips.page.getByRole("heading", { level: 3 })).toHaveText([
      "Today",
      "Yesterday",
    ]);
    // their names end with the time, which wouldn't fit on a card
    const newest = clips.card("13:58:20");
    await expect(newest).toContainText("Car (B AB 123) at Backyard");
    await expect(newest).not.toContainText("Jul 16");
    await expect(clips.card("13:00:00")).toContainText("Person at Front Door");
    await expect(clips.page.getByText("Parcel")).toHaveCount(0);
    // only rules put something in there
    await expect(clips.button("Add Export")).toHaveCount(0);
  });

  test("tells how long clips stay", async ({ frigateApp }) => {
    const { page } = await open(frigateApp, { limits: { max_gb: 2.5 } });
    await expect(
      page.getByText(
        "When all of them need more than 2.5 GB, the oldest are deleted. Choose Keep for the ones that should stay.",
      ),
    ).toBeVisible();
    const link = page.getByRole("link", { name: "Change rules and limits" });
    await expect(link).toHaveAttribute("href", "/settings?page=assistants");
  });

  for (const { limits, text } of [
    {
      limits: { keep_days: 30 },
      text: "Each clip is deleted after 30 days, or earlier when all of them need more than 10 GB.",
    },
    {
      limits: { enabled: false },
      text: "Saving clips automatically is off. Nothing is added here, and nothing is deleted.",
    },
  ]) {
    test(`says: ${text}`, async ({ frigateApp }) => {
      const { page } = await open(frigateApp, { limits });
      await expect(page.getByText(text)).toBeVisible();
    });
  }

  test("lets go of a clip that somebody wants to keep", async ({
    frigateApp,
  }) => {
    const clips = await open(frigateApp);
    await clips.card("13:58:20").getByRole("button", { name: "Keep" }).click();
    await expect(clips.toast("The clip is kept.")).toBeVisible();
    await expect(clips.card("13:58:20")).toHaveCount(0);
    expect(clips.server.asked).toEqual([
      {
        path: "POST exports/reassign",
        body: { ids: [NEWEST.id], export_case_id: null },
      },
    ]);

    // on a phone, it lies over the button
    await clips.toast("The clip is kept.").getByRole("button").click();
    await expect(clips.toast("The clip is kept.")).toHaveCount(0);

    await clips.page.getByRole("button", { name: /back/i }).click();
    await expect(clips.heading("Uncategorized Exports")).toBeVisible();
    // there, the time is the only way to tell clips apart
    await expect(clips.card(NEWEST.name)).toBeVisible();
  });

  test("lets go of several clips at once", async ({ frigateApp }) => {
    const clips = await open(frigateApp);
    await clips.startToSelect("13:58:20");
    await clips.card("13:00:00").click();
    await expect(clips.page.getByText("2 selected")).toBeVisible();
    // that's what Keep does, and it doesn't ask
    await expect(clips.button("Remove from Case")).toHaveCount(0);

    await clips.button("Keep").click();
    await expect(clips.toast("2 clips are kept.")).toBeVisible();
    await expect(clips.page.getByText("2 selected")).toHaveCount(0);
    await expect(clips.heading("Yesterday")).toBeVisible();
    await expect(clips.heading("Today")).toHaveCount(0);
    const ids = clips.server.asked.map(({ body }) => body?.ids?.sort());
    expect(ids).toEqual([[CLIPS[0].id, CLIPS[1].id].sort()]);
  });

  test("lets go of a clip that gets a name", async ({ frigateApp }) => {
    const clips = await open(frigateApp);
    const { page } = clips;
    const options = { name: "Export options" };
    await clips.card("13:58:20").getByRole("button", options).click();
    await page.getByRole("menuitem", { name: "Edit name" }).click();
    await page.getByRole("dialog").getByRole("searchbox").fill("The visitor");
    await clips.button("Save Export").click();
    await expect(clips.toast("Renamed and kept.")).toBeVisible();
    await expect(clips.card("13:58:20")).toHaveCount(0);
  });

  test("keeps a clip if the server can't let go of it", async ({
    frigateApp,
  }) => {
    const clips = await open(frigateApp);
    clips.server.isBroken = true;
    await clips.card("13:58:20").getByRole("button", { name: "Keep" }).click();
    await expect(clips.toast("The disk is full")).toBeVisible();
    await expect(clips.card("13:58:20")).toBeVisible();
  });

  test("isn't offered for what people save themselves", async ({
    frigateApp,
  }) => {
    const clips = await open(frigateApp, { path: "/export" });
    const options = { name: "Export options" };
    await clips.card("Parcel").getByRole("button", options).click();
    await clips.page.getByRole("menuitem", { name: "Add to case" }).click();
    await clips.page.getByRole("combobox").click();
    await expect(clips.page.getByRole("option")).toHaveText([
      "Break-in",
      "Create new case",
    ]);
  });

  test("shows viewers how to have a clip for longer", async ({
    frigateApp,
  }) => {
    const clips = await open(frigateApp, { profile: viewerProfile() });
    const { page } = clips;
    await expect(
      page.getByText("Download the ones that you want to have for longer."),
    ).toBeVisible();
    await expect(clips.card("13:58:20")).toBeVisible();
    await expect(clips.button("Keep")).toHaveCount(0);
    await expect(page.getByRole("link", { name: /limits/ })).toHaveCount(0);

    await clips.button("Export options").first().click();
    await expect(page.getByRole("menuitem")).toHaveText([
      "Share export",
      "Download video",
    ]);
  });

  test("loads more clips for those who scroll", async ({ frigateApp }) => {
    const many = Array.from({ length: 60 }, (_, i) => clip(60 * i));
    const clips = await open(frigateApp, { server: new ExportServer(many) });
    const cards = clips.button("Export options");
    await expect(cards).toHaveCount(24);
    expect(await covered(clips.page)).toBe(0);
    await cards.last().scrollIntoViewIfNeeded();
    await expect(cards).toHaveCount(48);
    await cards.last().scrollIntoViewIfNeeded();
    await expect(cards).toHaveCount(60);
    expect(await covered(clips.page)).toBe(0);
    await expect(clips.page.getByText("60 exports")).toBeVisible();
  });

  test("tells when there's nothing to see", async ({ frigateApp }) => {
    const clips = await open(frigateApp);
    await clips.page.getByPlaceholder("Search").fill("zebra");
    await expect(clips.page.getByText("No exports found")).toBeVisible();
    await expect(clips.page.getByText("No clips yet")).toHaveCount(0);
  });

  test("is empty at first", async ({ frigateApp }) => {
    const { page } = await open(frigateApp, {
      server: new ExportServer([OWN]),
    });
    await expect(page.getByText("No clips yet")).toBeVisible();
  });

  test("can be deleted without its clips", async ({ frigateApp }) => {
    const clips = await open(frigateApp);
    await clips.button("Delete Case").click();
    const question = clips.page.getByRole("alertdialog");
    await expect(question).toContainText(
      "The clips in it are kept, and move to the uncategorized exports. The next clip that a rule saves makes a new case.",
    );
    await question.getByRole("button", { name: "Delete", exact: true }).click();
    await expect(question).toHaveCount(0);
    expect(clips.server.asked).toEqual([
      { path: "DELETE cases/automatic_clips", body: null },
    ]);
  });
});
