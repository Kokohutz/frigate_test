/**
 * The assistants -- MEDIUM tier.
 *
 * Where they send what they find out, which is set up on the page for messages, what
 * they did lately, and how much room their clips may take.
 */
import { test, expect, type FrigateApp } from "../../fixtures/frigate-test";
import {
  MessageServer,
  NOW,
  openMessages,
  TELEGRAM,
  TIMEZONE,
} from "../../helpers/messages";

const MB = 1024 ** 2;

/** What they have done, the newest first. */
const ACTIVITY = [
  {
    ...{ kind: "watch", name: "gate", outcome: "error", used_model: false },
    summary: "The camera is offline",
    ...{ since: NOW - 3 * 3600, ts: NOW - 60 },
  },
  {
    ...{ kind: "recap", name: "", outcome: "ok", used_model: true },
    summary: "A quiet day with two visitors.",
    ...{ since: NOW - 26 * 3600, ts: NOW - 26 * 3600 },
  },
];

type Setup = {
  autoClips?: object;
  models?: { vision: string | null; text: string | null };
  hasProvider?: boolean;
  /** Whether nothing goes to Telegram. */
  isLocal?: boolean;
};

async function openAssistants(
  app: FrigateApp,
  {
    autoClips = {},
    models = { vision: null, text: null },
    hasProvider = false,
    isLocal = false,
  }: Setup = {},
) {
  const server = new MessageServer(
    { channels: TELEGRAM },
    {
      assistants: {
        ...{ enabled: true, channels: ["telegram", "discord"] },
        auto_clips: autoClips,
      } as object,
      genai: hasProvider ? { writer: { provider: "openai", roles: [] } } : {},
      local_mode: isLocal,
    },
  );
  server.channels.telegram = { is_blocked: isLocal };
  await app.page.route("**/api/assistants/status", (route) =>
    route.fulfill({
      json: {
        ...{ enabled: true, running: true, calls_today: 1, max_calls: 200 },
        ...{ away_since: null, next_recap: null, watches: {} },
        ...{ activity: ACTIVITY, clips: { count: 38, size: 412 * MB } },
        models,
        channels: Object.fromEntries(
          Object.entries(server.describe().channels).map(
            ([channel, { is_ready }]) => [channel, is_ready],
          ),
        ),
        blocked_channels: Object.entries(server.describe().channels)
          .filter(([, { is_blocked }]) => is_blocked)
          .map(([channel]) => channel),
      },
    }),
  );
  return await openMessages(app, server, { path: "/settings?page=assistants" });
}

test.use({ timezoneId: TIMEZONE });

test.describe("The assistants @medium @mobile", () => {
  test("send to what's set up for messages", async ({ frigateApp }) => {
    const messages = await openAssistants(frigateApp);
    const { page, server } = messages;
    const chip = (name: string) => messages.chip("Where messages go", name);
    await expect(chip("Telegram")).toHaveAttribute("aria-pressed", "true");
    await expect(chip("ntfy")).toHaveAttribute("aria-pressed", "false");
    await expect(page.getByText("Not set up yet: Discord.")).toBeVisible();

    await chip("Discord").click();
    await expect(page.getByText("Not set up yet: Discord.")).toHaveCount(0);
    expect(server.saved).toEqual([{ assistants: { channels: ["telegram"] } }]);
    await expect(chip("Discord")).toHaveAttribute("aria-pressed", "false");

    await page.getByRole("link", { name: "Set up messages" }).click();
    await expect(page.getByText("Tell me when…")).toBeVisible();
  });

  test("need a model, in local mode one at home", async ({ frigateApp }) => {
    const { page } = await openAssistants(frigateApp, { isLocal: true });
    const openLocalMode = page.getByRole("link", { name: "Open local mode" });
    await expect(page.getByText("No AI model is set up.")).toBeVisible();
    await expect(openLocalMode).toHaveCount(0);
    await expect(
      page.getByText("Blocked by local mode: Telegram"),
    ).toBeVisible();

    // there is a provider, but on the internet
    await openAssistants(frigateApp, { isLocal: true, hasProvider: true });
    await expect(
      page.getByText(
        "Local mode is on, so only an AI model in your own network can be used.",
      ),
    ).toBeVisible();
    await expect(openLocalMode).toHaveAttribute(
      "href",
      "/settings?page=localMode",
    );

    // now one at home
    await openAssistants(frigateApp, {
      ...{ isLocal: true, hasProvider: true },
      models: { vision: "llava", text: "qwen" },
    });
    await expect(page.getByText("llava", { exact: true })).toBeVisible();
    await expect(openLocalMode).toHaveCount(0);
  });

  test("tell what they did, and trouble only once", async ({ frigateApp }) => {
    const { page } = await openAssistants(frigateApp);
    const entries = page.getByRole("listitem");
    const offline = entries.filter({ hasText: "The camera is offline" });
    await expect(offline).toHaveCount(1);
    await expect(offline).toContainText("Watch · gate · 11:00 – 13:59");
    await expect(
      entries.filter({ hasText: "A quiet day with two visitors." }),
    ).toContainText("Recap · Jul 15, 12:00 · used the model");
  });

  test("save clips within limits", async ({ frigateApp }) => {
    const { page, server } = await openAssistants(frigateApp, {
      autoClips: { enabled: true },
    });
    const room = page.getByRole("combobox", { name: "Use at most" });
    const age = page.getByRole("combobox", { name: "Keep each clip for" });
    await expect(room).toHaveText("10 GB");
    await expect(age).toHaveText("As long as there's room");

    await room.click();
    await page.getByRole("option", { name: "50 GB", exact: true }).click();
    await expect(room).toHaveText("50 GB");
    await age.click();
    await page.getByRole("option", { name: "30 days", exact: true }).click();
    await expect(age).toHaveText("30 days");
    await age.click();
    await page.getByRole("option", { name: "As long as there's room" }).click();
    await expect(age).toHaveText("As long as there's room");
    expect(server.saved).toEqual(
      [{ max_gb: 50 }, { keep_days: 30 }, { keep_days: null }].map(
        (auto_clips) => ({ assistants: { auto_clips } }),
      ),
    );

    await expect(page.getByText("38 clips use 412 MiB now.")).toBeVisible();
    await page.getByRole("link", { name: "Show clips" }).click();
    await expect(page).toHaveURL(/\/export\?caseId=automatic_clips$/);
  });

  test("show a limit that isn't in the list", async ({ frigateApp }) => {
    const { page } = await openAssistants(frigateApp, {
      autoClips: { enabled: true, max_gb: 7.5, keep_days: 45 },
    });
    await expect(
      page.getByRole("combobox", { name: "Use at most" }),
    ).toHaveText("7.5 GB");
    await expect(
      page.getByRole("combobox", { name: "Keep each clip for" }),
    ).toHaveText("45 days");
  });

  test("don't delete clips while they don't save any", async ({
    frigateApp,
  }) => {
    const { page } = await openAssistants(frigateApp);
    await expect(
      page.getByText("38 clips use 412 MiB now. Nothing is deleted while this"),
    ).toBeVisible();
    await expect(
      page.getByRole("combobox", { name: "Use at most" }),
    ).toHaveCount(0);
  });
});
