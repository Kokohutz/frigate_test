/**
 * The assistants -- MEDIUM tier.
 *
 * Where they send what they find out, which is set up on the page for messages, and what
 * they did lately.
 */
import { test, expect, type FrigateApp } from "../../fixtures/frigate-test";
import {
  MessageServer,
  NOW,
  openMessages,
  TELEGRAM,
  TIMEZONE,
} from "../../helpers/messages";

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

async function openAssistants(app: FrigateApp) {
  const server = new MessageServer(
    { channels: TELEGRAM },
    {
      assistants: {
        ...{ enabled: true, channels: ["telegram", "discord"] },
      } as object,
    },
  );
  await app.page.route("**/api/assistants/status", (route) =>
    route.fulfill({
      json: {
        ...{ enabled: true, running: true, calls_today: 1, max_calls: 200 },
        ...{ away_since: null, next_recap: null, watches: {} },
        activity: ACTIVITY,
        models: { vision: null, text: null },
        channels: Object.fromEntries(
          Object.entries(server.describe().channels).map(
            ([channel, { is_ready }]) => [channel, is_ready],
          ),
        ),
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
});
