/**
 * Messages about what somebody wants to know -- HIGH tier.
 *
 * The rules and what they would have told, the messengers and devices that the messages
 * go to, what becomes of them, and the calculations behind all that. The stand-in for
 * the server keeps what's saved, and hides what's secret like the real one.
 */
import type { Page } from "@playwright/test";
import { test, expect } from "../../fixtures/frigate-test";
import { BASE_CONFIG } from "../../fixtures/mock-data/config";
import { viewerProfile } from "../../fixtures/mock-data/profile";
import {
  allowPush,
  delivery,
  type MessagesPage,
  MessageServer,
  NOW,
  openMessages,
  sent,
  somePreview,
  TELEGRAM,
  TIMEZONE,
} from "../../helpers/messages";
import { SAM } from "../../helpers/paths";
import { CONFIG_SCHEMA } from "../../helpers/second-disk";
import { REDACTED_CREDENTIAL_SENTINEL } from "../../../src/lib/const";
import {
  completeSettings,
  isComplete,
  makeTopic,
  readSettings,
  writeSettings,
} from "../../../src/lib/messages/channels";
import {
  findIssues,
  findMissing,
  getTemplates,
  getUsualChannels,
  isAboutTheSame,
  makeRule,
  makeUnique,
  pickCamera,
  placeKindOf,
  shapeOf,
  shorten,
  withCameras,
  withPlace,
} from "../../../src/lib/messages/rules";
import {
  getNewTimezone,
  getOwnTimezone,
  isSameTimezone,
} from "../../../src/lib/messages/timezone";
import type { CameraConfig } from "../../../src/types/frigateConfig";
import { WEEKDAYS } from "../../../src/types/messages";

const HOUR = 3600;

const NIGHT = {
  name: "Person at night",
  objects: ["person"],
  ...{ start: "22:00", end: "06:00" },
  channels: ["telegram" as const],
};

const LINE = {
  name: "Driveway",
  cameras: ["front_door"],
  line: "0.5,0.3,0.5,0.9",
  channels: ["telegram" as const],
};

/** Somebody who has a bot for Telegram already. */
const withTelegram = (rules: ConstructorParameters<typeof MessageServer>[0]) =>
  new MessageServer({ channels: TELEGRAM, ...rules });

/** What was saved last. */
const last = ({ saved }: MessageServer) => saved.at(-1);

/** The rule that was looked up last. */
const lookedUp = ({ asked: { preview } }: MessageServer) =>
  preview.at(-1)?.rule;

test.use({ timezoneId: TIMEZONE });

test.describe("Rules for messages @high @mobile", () => {
  test("start from what many people want to know", async ({ frigateApp }) => {
    const server = withTelegram({});
    const messages = await openMessages(frigateApp, server);
    const { page } = messages;
    const templates = page.locator("[data-add-rule]");
    await expect(templates).toHaveText([
      "Somebody comes at nightBetween 22:00 and 06:00, on any camera.",
      /^A car comes/,
      /^Somebody stays/,
      /^Somebody crosses a line/,
      /^Something unusual happens/,
      "Nobody comesLike when nobody is home from school between 13:00 and 15:00.",
      /^Something else/,
    ]);

    await templates.first().click();
    await expect(page.getByRole("heading", { name: "New rule" })).toBeFocused();
    await expect(messages.nameField).toHaveAttribute(
      "placeholder",
      "Person at night",
    );
    await expect(messages.chip("Who or what", "Person")).toHaveAttribute(
      "aria-pressed",
      "true",
    );
    await expect(
      messages.option("Time of the day", "Between two times"),
    ).toBeChecked();
    await expect(page.getByLabel("From", { exact: true })).toHaveValue("22:00");
    await expect(page.getByLabel("Until", { exact: true })).toHaveValue(
      "06:00",
    );
    // what works already is chosen
    await expect(messages.chip("Send it to", "Telegram")).toHaveAttribute(
      "aria-pressed",
      "true",
    );
    await expect(messages.preview.getByRole("status")).toContainText(
      /^21\s*messages/,
    );
    expect(lookedUp(server)).toMatchObject({
      ...{ objects: ["person"], start: "22:00", end: "06:00" },
      channels: [],
    });

    await messages.button("Save").click();
    await expect(messages.rule("Person at night")).toBeFocused();
    await expect(messages.rule("Person at night")).toContainText(
      "Person · All cameras · 22:00 – 06:00 · Telegram",
    );
    // the file only gets what's special about it
    expect(server.saved).toEqual([{ messages: { rules: [NIGHT] } }]);
  });

  test("can be changed, and closing them loses nothing", async ({
    frigateApp,
  }) => {
    const server = withTelegram({ rules: [NIGHT] });
    const messages = await openMessages(frigateApp, server);
    const { page, nameField } = messages;
    await messages.rule("Person at night").click();
    await expect(
      page.getByRole("heading", { name: "Change rule" }),
    ).toBeFocused();
    await expect(nameField).toHaveValue("Person at night");

    // nothing has changed yet, so there's nothing to say
    await messages.button("Cancel").click();
    await expect(messages.rule("Person at night")).toBeFocused();
    await expect(messages.button("Undo")).toHaveCount(0);

    await messages.rule("Person at night").click();
    await nameField.fill("Burglar");
    await messages.chip("Cameras", "Backyard").click();
    await messages.chip("Days", "Sat").click();
    await messages.chip("Days", "Sun").click();
    await expect(
      page.getByText("The hours after midnight belong to the day before."),
    ).toBeVisible();
    await messages.button("Cancel").click();
    await expect(page.getByText("Your changes weren't saved.")).toBeVisible();
    expect(server.saved).toHaveLength(0);
    await messages.button("Undo").click();
    await expect(nameField).toHaveValue("Burglar");
    await expect(messages.chip("Cameras", "Backyard")).toHaveAttribute(
      "aria-pressed",
      "true",
    );

    await messages.button("Save").click();
    await expect(messages.rule("Burglar")).toBeFocused();
    await expect(messages.rule("Burglar")).toContainText(
      "Person · Backyard · Mon – Fri, 22:00 – 06:00",
    );
    await expect(messages.rule("Person at night")).toHaveCount(0);
    expect(server.settings.rules).toHaveLength(1);
    expect(server.rule).toMatchObject({
      ...{ name: "Burglar", cameras: ["backyard"] },
      days: ["monday", "tuesday", "wednesday", "thursday", "friday"],
    });
  });

  test("can be deleted, and come back where they were", async ({
    frigateApp,
  }) => {
    const others = [{ name: "First" }, { name: "Last" }];
    const server = withTelegram({ rules: [others[0], NIGHT, others[1]] });
    const messages = await openMessages(frigateApp, server);
    const names = () => server.settings.rules.map(({ name }) => name);
    await messages.rule("Person at night").click();
    await messages.button("Delete").click();
    await expect(
      messages.page.getByText("Deleted: Person at night"),
    ).toBeVisible();
    await expect(messages.rule("Person at night")).toHaveCount(0);
    expect(names()).toEqual(["First", "Last"]);

    await messages.button("Undo").click();
    await expect(messages.rule("Person at night")).toBeVisible();
    expect(names()).toEqual(["First", "Person at night", "Last"]);
    expect(server.settings.rules[1]).toEqual(makeRule(NIGHT));
  });

  test("can be switched off", async ({ frigateApp }) => {
    const server = withTelegram({ rules: [NIGHT, LINE] });
    const messages = await openMessages(frigateApp, server);
    const night = messages.switchOf("Person at night");
    await expect(night).toBeChecked();
    await night.click();
    await expect(night).not.toBeChecked();
    await expect.poll(() => server.rule.enabled).toBe(false);
    expect(server.settings.rules[1].enabled).toBe(true);
    await expect(night).toBeEnabled();
    await night.click();
    await expect.poll(() => server.rule.enabled).toBe(true);
    await expect(night).toBeChecked();
  });

  test("don't overwrite what somebody else has changed", async ({
    frigateApp,
  }) => {
    const server = withTelegram({ rules: [NIGHT] });
    const messages = await openMessages(frigateApp, server);
    await messages.rule("Person at night").click();
    server.settings.rules.push(makeRule(LINE));
    await messages.nameField.fill("Burglar");
    await messages.button("Save").click();
    await expect(messages.rule("Burglar")).toBeVisible();
    await expect(messages.rule("Driveway")).toBeVisible();
    expect(server.settings.rules).toHaveLength(2);
  });

  test("say what they still need", async ({ frigateApp }) => {
    const server = withTelegram({});
    const messages = await openMessages(frigateApp, server);
    const { page } = messages;
    const save = messages.button("Save");
    await page.getByRole("button", { name: /^Something else/ }).click();
    await expect(save).toBeEnabled();

    await messages.option("Part of the picture", "Zones").click();
    await expect(save).toBeDisabled();
    await expect(save).toHaveAccessibleDescription("Choose at least one zone.");
    await expect(messages.preview).toContainText(
      "As soon as the rule is complete",
    );
    await messages.chip("Zones", "Walkway").click();
    await expect(save).toBeEnabled();

    await messages.option("Time of the day", "Between two times").click();
    await page.getByLabel("Until", { exact: true }).fill("22:00");
    await expect(save).toBeDisabled();
    await expect(save).toHaveAccessibleDescription(
      "Choose two different times.",
    );
    await page.getByLabel("Until", { exact: true }).fill("23:30");
    await expect(save).toBeEnabled();

    await messages.chip("Send it to", "Telegram").click();
    await expect(save).toBeDisabled();
    await expect(save).toHaveAccessibleDescription("Choose where to send it.");
    await messages.chip("Send it to", "Telegram").click();
    await save.click();
    await expect(messages.rule("Anything at night – Front Door")).toHaveCount(
      0,
    );
    await expect(messages.rule("Anything at night")).toContainText(
      "Anything · All cameras (Walkway) · 22:00 – 23:30",
    );
  });

  test("can be about certain people, and about nobody", async ({
    frigateApp,
  }) => {
    const server = withTelegram({});
    const messages = await openMessages(frigateApp, server);
    const { page } = messages;
    await page.route("**/api/sub_labels**", (route) =>
      route.fulfill({ json: ["Sam", "Robin"] }),
    );
    await page.getByRole("button", { name: /^Nobody comes/ }).click();
    const names = page.getByRole("combobox", {
      name: "Only these people or vehicles",
    });
    await names.fill("Robin");
    await names.press("Enter");
    // going on is enough, too
    await names.fill("Sam");
    await messages.nameField.click();
    await expect(messages.button("Remove Sam")).toBeVisible();
    await messages.button("Remove Robin").click();
    await expect(messages.button("Remove Robin")).toHaveCount(0);

    // what's about somebody makes no sense here
    await expect(page.getByText("Only if it's unusual")).toHaveCount(0);
    await expect(page.getByText("With a picture", { exact: true })).toHaveCount(
      0,
    );
    await expect(page.getByText("Pause after each message")).toHaveCount(0);
    await messages.button("Save").click();
    await expect(messages.rule("Nobody came")).toContainText(
      "No sign of: Sam · All cameras · Mon – Fri, 13:00 – 15:00",
    );
  });

  test("tell why they don't work", async ({ frigateApp }) => {
    const server = withTelegram({
      rules: [
        { ...NIGHT, name: "Gone", cameras: ["attic"] },
        { ...NIGHT, name: "Blind", cameras: ["garage"] },
        { ...NIGHT, name: "Silent", channels: ["discord"] },
        { ...NIGHT, name: "Off", channels: ["slack"], enabled: false },
        NIGHT,
      ],
    });
    const messages = await openMessages(frigateApp, server);
    await expect(messages.rule("Gone")).toContainText(
      "This camera no longer exists: Attic",
    );
    await expect(messages.rule("Blind")).toContainText(
      "Object detection is off on its cameras.",
    );
    await expect(messages.rule("Silent")).toContainText(
      "Not set up yet: Discord",
    );
    // nobody expects anything from that one
    await expect(messages.rule("Off")).not.toContainText("Not set up yet");
    await expect(messages.rule("Person at night")).not.toContainText("yet");
  });

  test("that can't be saved stay open", async ({ frigateApp }) => {
    const server = withTelegram({ rules: [NIGHT] });
    server.refusal = "The disk is full";
    const messages = await openMessages(frigateApp, server);
    const { page } = messages;
    const why = page.getByText("Couldn't save this: The disk is full");
    await messages.switchOf("Person at night").click();
    await expect(why).toBeVisible();
    await expect(messages.switchOf("Person at night")).toBeChecked();

    await messages.rule("Person at night").click();
    await messages.nameField.fill("Burglar");
    await messages.button("Save").click();
    await expect(why).toHaveCount(2);
    await expect(messages.nameField).toHaveValue("Burglar");
    server.refusal = null;
    await messages.button("Save").click();
    await expect(messages.rule("Burglar")).toBeVisible();
  });

  test("bring the time zone of the one who makes them", async ({
    frigateApp,
  }) => {
    const server = withTelegram({});
    // most containers think that they are there
    server.status.timezone = "UTC";
    const messages = await openMessages(frigateApp, server);
    const { page } = messages;
    await page.getByRole("button", { name: /^Somebody stays/ }).click();
    await expect(messages.preview.getByRole("status")).toBeVisible();
    expect(server.asked.preview.at(-1)?.timezone).toBe("");
    await messages.option("Time of the day", "Between two times").click();
    await expect
      .poll(() => server.asked.preview.at(-1)?.timezone)
      .toBe(TIMEZONE);
    await messages.button("Save").click();
    await expect(messages.rule("Person stays")).toBeVisible();
    expect(server.settings.timezone).toBe(TIMEZONE);
  });

  test("close with the phone's own button, and only they", async ({
    frigateApp,
  }) => {
    test.skip(!frigateApp.isMobile, "There's nothing around it on a desktop");
    const messages = await openMessages(
      frigateApp,
      withTelegram({ rules: [NIGHT] }),
    );
    const { page } = messages;
    await messages.rule("Person at night").click();
    await messages.nameField.fill("Burglar");
    await page.goBack();
    await expect(messages.rule("Person at night")).toBeVisible();
    await expect(page.getByText("Your changes weren't saved.")).toBeVisible();

    // it works again after they have been closed in another way
    await messages.rule("Person at night").click();
    await messages.button("Cancel").click();
    await expect(messages.rule("Person at night")).toBeVisible();
    await page.goBack();
    await expect(messages.rule("Person at night")).toHaveCount(0);
    await expect(page).toHaveURL(/\/settings/);
  });
});

test.describe("A place in the picture @high @mobile", () => {
  test("is a line where most people go, which can be dragged", async ({
    frigateApp,
  }) => {
    const server = withTelegram({});
    server.objects = [SAM];
    const messages = await openMessages(frigateApp, server);
    const { page } = messages;
    await page
      .getByRole("button", { name: /^Somebody crosses a line/ })
      .click();
    const end = messages.handle("Move end 1 of the line");
    await expect(end).toBeVisible();
    expect(server.asked.objects).toContain("front_door");
    await expect(messages.option("Cameras", "Front Door")).toBeChecked();
    const lineOf = () => lookedUp(server)?.line.split(",").map(Number);
    await expect.poll(lineOf).toHaveLength(4);
    const [x1, y1, x2, y2] = lineOf()!;
    // Sam goes to the right there
    expect(x1).toBeCloseTo(0.5, 1);
    expect(x2).toBeCloseTo(0.5, 1);
    expect((y1 + y2) / 2).toBeCloseTo(0.6, 1);

    await messages.drag([x1, y1], [0.2, 0.3]);
    await expect(end).toHaveAttribute(
      "aria-valuetext",
      "20% from the left, 30% from the top",
    );
    await expect
      .poll(lineOf)
      .toEqual([
        expect.closeTo(0.2, 2),
        expect.closeTo(0.3, 2),
        expect.closeTo(x2, 2),
        expect.closeTo(y2, 2),
      ]);

    const directions = page.getByRole("radiogroup", { name: "Direction" });
    await expect(directions.getByRole("radio")).toHaveCount(3);
    await expect(messages.option("Direction", "Both ways")).toBeChecked();
    await directions.getByRole("radio").nth(2).click();
    await expect.poll(() => lookedUp(server)?.direction).toBe("right");
    // nobody can stay on a line
    await expect(page.getByLabel("Tell me", { exact: true })).toHaveCount(0);

    await messages.button("Save").click();
    await expect(messages.page.locator("[data-rule]")).toHaveCount(1);
    expect(server.rule).toMatchObject({
      ...{ cameras: ["front_door"], direction: "right" },
      line: lookedUp(server)!.line,
    });
    expect(server.rule.name).toMatch(/^Person crosses the line .+ Front Door$/);
  });

  test("is an area that can be moved with keys", async ({ frigateApp }) => {
    const server = withTelegram({
      rules: [{ ...LINE, line: "", area: "0.2,0.4,0.6,0.4,0.6,0.8,0.2,0.8" }],
    });
    const messages = await openMessages(frigateApp, server);
    const { page } = messages;
    await messages.rule("Driveway").click();
    const corner = messages.handle("Move corner 1 of the area");
    await corner.press("Shift+ArrowLeft");
    await corner.press("ArrowUp");
    await expect(corner).toHaveAttribute(
      "aria-valuetext",
      "15% from the left, 39% from the top",
    );
    await expect
      .poll(() => lookedUp(server)?.area)
      .toBe("0.15,0.39,0.6,0.4,0.6,0.8,0.2,0.8");

    // having a look at something else doesn't lose it
    await messages.option("Part of the picture", "All of it").click();
    await expect.poll(() => lookedUp(server)?.area).toBe("");
    await messages.option("Part of the picture", "Area").click();
    await expect.poll(() => lookedUp(server)?.area).toMatch(/^0\.15,0\.39,/);
    await expect(page.getByLabel("Tell me", { exact: true })).toBeVisible();

    // but it's no use in the picture of another camera
    await messages.option("Cameras", "Backyard").click();
    await expect
      .poll(() => lookedUp(server))
      .toMatchObject({ cameras: ["backyard"], area: expect.any(String) });
    expect(lookedUp(server)?.area).not.toMatch(/^0\.15,0\.39,/);
  });
});

test.describe("What a rule would have told @high @mobile", () => {
  test("is there while somebody makes it", async ({ frigateApp }) => {
    const server = withTelegram({ rules: [NIGHT] });
    const messages = await openMessages(frigateApp, server);
    const { preview } = messages;
    await messages.rule("Person at night").click();
    await expect(preview.getByRole("status")).toHaveText(
      "21messagesIn the last 7 days. It happened 42 times, but the pause keeps some back.",
    );
    await expect(
      preview.getByRole("list", { name: "Messages per day" }).locator("li"),
    ).toHaveText(["0Fri", "1Sat", "2Sun", "3Mon", "4Tue", "5Wed", "6Thu"]);
    const examples = preview.getByRole("link", { name: "Open in Explore" });
    await expect(examples).toHaveCount(4);
    await expect(examples.first()).toHaveAttribute(
      "href",
      "/explore?event_id=person-0",
    );
    await expect(preview.getByText("Person at 14:00")).toBeVisible();
    await preview.getByRole("button", { name: "Show more" }).click();
    await expect(examples).toHaveCount(6);

    server.preview = somePreview({ count: 90, known_since: NOW - 48 * HOUR });
    await messages.chip("Who or what", "Person").click();
    await expect(preview.getByRole("status")).toContainText("90messages");
    await expect(preview).toContainText(
      "That's a lot. A longer pause helps, or a line or an area on the picture.",
    );
    await expect(preview).toContainText(
      "What these cameras have saved only goes back to Jul 14.",
    );

    server.preview = somePreview({ count: 0, known_since: null, messages: [] });
    await messages.chip("Who or what", "Person").click();
    await expect(preview).toContainText(
      "These cameras haven't saved anything yet, so nobody can tell.",
    );
  });

  test("isn't needed to save it", async ({ frigateApp }) => {
    const server = withTelegram({ rules: [NIGHT] });
    server.preview = null;
    const messages = await openMessages(frigateApp, server);
    await messages.rule("Person at night").click();
    await expect(messages.preview).toContainText(
      "Couldn't look up what it would have sent. You can still save it.",
    );
    await messages.nameField.fill("Burglar");
    await messages.button("Save").click();
    await expect(messages.rule("Burglar")).toBeVisible();
  });

  test.use({ expectedErrors: [/500 .*messages\/preview/] });
});

test.describe("Where messages go @high @mobile", () => {
  /** Something is wrong with what was entered. */
  const refused = { success: false, trouble: "refused" } as const;

  const stateOf = ({ page }: MessagesPage, name: string) =>
    page
      .getByRole("listitem")
      .filter({ hasText: name })
      .filter({ has: page.locator("[aria-expanded]") });

  test("can be Telegram, which finds the chat by itself", async ({
    frigateApp,
  }) => {
    const server = new MessageServer();
    const messages = await openMessages(frigateApp, server);
    const { page } = messages;
    await messages.button("Set up Telegram").click();
    const find = messages.button("Find chats");
    const store = messages.button("Send test and save");
    await expect(find).toBeDisabled();
    await expect(store).toBeDisabled();
    await expect(
      page.getByRole("link", { name: "@BotFather" }),
    ).toHaveAttribute("href", "https://t.me/BotFather");

    const token = page.getByLabel("Token of the bot", { exact: true });
    await token.fill(" 123:made-up ");
    await expect(token).toHaveAttribute("type", "password");
    await messages.button("Show Token of the bot").click();
    await expect(token).toHaveAttribute("type", "text");

    // most people forget that at first
    server.chats = { success: true, bot: "our_frigate_bot", chats: [] };
    await find.click();
    await expect(
      page.getByText("Nobody has written to @our_frigate_bot"),
    ).toBeVisible();
    server.chats.chats = [
      { id: "4711", name: "Sam" },
      { id: "-1002", name: "Our house" },
    ];
    await find.click();
    await messages.option("Found chats", "Our house").click();
    await expect(page.getByLabel("Chat", { exact: true })).toHaveValue("-1002");
    server.chats.chats = [{ id: "4711", name: "Sam" }];
    await find.click();
    await expect(messages.option("Found chats", "Sam")).toBeChecked();
    expect(server.asked.chats.at(-1)).toEqual({ bot_token: "123:made-up" });

    await store.click();
    await expect(
      page.getByText("Telegram works. A test message is there."),
    ).toBeVisible();
    await expect(stateOf(messages, "Telegram")).toContainText(
      "Sends to chat 4711",
    );
    expect(server.asked.test).toHaveLength(1);
    expect(server.asked.test[0]).toMatchObject({
      channel: "telegram",
      settings: { chat_id: "4711" },
    });
    expect(last(server)).toEqual({
      messages: {
        channels: { telegram: { bot_token: "123:made-up", chat_id: "4711" } },
      },
    });

    // it can't be seen again, but it's still used
    await messages.button("Change Telegram").click();
    await expect(token).toHaveValue("");
    await expect(token).toHaveAttribute("placeholder", /[Ss]aved/);
    await find.click();
    await expect
      .poll(() => server.asked.chats.at(-1)?.bot_token)
      .toBe(REDACTED_CREDENTIAL_SENTINEL);
  });

  test("is tried before it's saved", async ({ frigateApp }) => {
    const server = new MessageServer();
    server.answer = { ...refused, detail: "Unknown Webhook" };
    const messages = await openMessages(frigateApp, server);
    const { page } = messages;
    await messages.button("Set up Discord").click();
    const address = page.getByLabel("Webhook URL", { exact: true });
    await address.fill("https://discord.com/api/webhooks/1/wrong");
    await expect(messages.button("Save anyway")).toHaveCount(0);
    await address.press("Enter");
    await expect(
      page.getByText(
        "It didn't accept the message. Check what's entered here.",
      ),
    ).toBeVisible();
    await expect(page.getByText("Unknown Webhook")).toBeVisible();
    expect(server.saved).toHaveLength(0);

    // that was about another one
    await address.fill("https://discord.com/api/webhooks/1/right");
    await expect(page.getByText("Unknown Webhook")).toHaveCount(0);
    await address.press("Enter");
    await messages.button("Save anyway").click();
    await expect(messages.button("Change Discord")).toBeFocused();
    expect(last(server)).toEqual({
      messages: {
        channels: {
          discord: { webhook_url: "https://discord.com/api/webhooks/1/right" },
        },
      },
    });
  });

  test("can be a topic that nobody guesses", async ({ frigateApp }) => {
    const server = new MessageServer();
    const messages = await openMessages(frigateApp, server);
    const { page } = messages;
    await messages.button("Set up ntfy").click();
    await messages.button("Make one up").click();
    // to be typed into the app
    const topic = page.getByText(/^frigate-[a-z2-9]{16}$/);
    await expect(topic).toBeVisible();
    const chosen = await topic.textContent();
    await expect(page.getByLabel("Server", { exact: true })).toHaveValue(
      "https://ntfy.sh",
    );
    await messages.button("Send test and save").click();
    await expect(messages.button("Change ntfy")).toBeVisible();
    expect(server.asked.test[0].settings).toEqual({
      ...{ url: "https://ntfy.sh", topic: chosen, token: "" },
    });
    expect(last(server)).toEqual({
      messages: {
        channels: { ntfy: { url: null, topic: chosen, token: null } },
      },
    });
  });

  test("can be taken away again", async ({ frigateApp }) => {
    const server = withTelegram({ rules: [NIGHT] });
    const messages = await openMessages(frigateApp, server);
    const { page } = messages;
    await messages.button("Change Telegram").click();
    await messages.button("Remove").click();
    const dialog = page.getByRole("alertdialog", { name: "Remove Telegram?" });
    await expect(dialog).toContainText("Its settings are deleted.");
    await dialog.getByRole("button", { name: "Cancel" }).click();
    await expect(dialog).toHaveCount(0);
    expect(server.saved).toHaveLength(0);

    await messages.button("Remove").click();
    await dialog.getByRole("button", { name: "Remove" }).click();
    await expect(messages.button("Set up Telegram")).toBeFocused();
    // also what was there before this page
    expect(last(server)).toEqual({
      messages: { channels: { telegram: null } },
      event_router: { sinks: { telegram: null } },
    });
    await expect(messages.rule("Person at night")).toContainText(
      "Not set up yet: Telegram",
    );
  });

  test("can be set up in the middle of a rule", async ({ frigateApp }) => {
    const server = withTelegram({});
    const messages = await openMessages(frigateApp, server);
    const { page } = messages;
    await page.getByRole("button", { name: /^Somebody comes at/ }).click();
    await messages.nameField.fill("Burglar");
    await messages.chip("Send it to", "Webhook").click();
    const address = page.getByLabel("Address", { exact: true });
    await address.fill("http://192.168.1.10/frigate");
    await address.press("Enter");
    await expect(address).toHaveCount(0);
    await expect(messages.nameField).toHaveValue("Burglar");

    // and it can be dropped there, too
    await messages.chip("Send it to", "Slack").click();
    await expect(page.getByText("Set up Slack")).toBeVisible();
    await page.locator("form").getByRole("button", { name: "Cancel" }).click();
    await expect(messages.chip("Send it to", "Slack")).toHaveAttribute(
      "aria-pressed",
      "false",
    );
    await messages.button("Save").click();
    await expect(messages.rule("Burglar")).toBeVisible();
    expect(server.rule.channels).toEqual(["telegram", "webhook"]);
  });

  test("shows what doesn't get through", async ({ frigateApp }) => {
    const server = withTelegram({
      channels: { ...TELEGRAM, webhook: { url: REDACTED_CREDENTIAL_SENTINEL } },
    });
    server.channels.telegram = { last_sent: NOW - HOUR };
    server.channels.webhook = {
      waiting: 3,
      problem: {
        ...{ since: NOW - 2 * HOUR, trouble: "unreachable" },
        ...{ detail: "Connection refused", is_final: false },
      },
    };
    const messages = await openMessages(frigateApp, server);
    await expect(stateOf(messages, "Telegram")).toContainText(
      "Sends to chat 4711 · last message 13:00",
    );
    const webhook = stateOf(messages, "Webhook");
    await expect(webhook).toContainText("Ready · 3 messages are waiting");
    await expect(webhook).toContainText(
      "Is the address right, and can Frigate's server reach it? (Connection refused) Since 12:00",
    );
    await expect(stateOf(messages, "Slack")).toContainText(
      "Writes to a channel, without pictures.",
    );
  });
});

test.describe("Messages on this device @high @mobile", () => {
  test("need an e-mail address, and then a tap", async ({ frigateApp }) => {
    const server = new MessageServer();
    const { page } = frigateApp;
    await allowPush(page);
    const messages = await openMessages(frigateApp, server);
    await messages.button("Set up Push notifications").click();
    const email = page.getByLabel("E-mail address", { exact: true });
    await email.fill("test@example.invalid");
    await messages.button("Continue").click();
    await messages.button("Get messages on this device").click();
    expect(last(server)).toEqual({
      notifications: { email: "test@example.invalid" },
    });
    await expect(page.getByText("This device gets messages.")).toBeVisible();
    await expect(
      page.getByText("1 device gets them altogether."),
    ).toBeVisible();
    expect(server.devices.size).toBe(1);

    await messages.button("Send a test").click();
    await expect(
      page.getByText("It's on its way and should show up within seconds."),
    ).toBeVisible();
    expect(server.asked.test).toEqual([{ channel: "push", settings: {} }]);

    // the server hears about that, too
    await messages.button("Stop on this device").click();
    await expect(messages.button("Get messages on this device")).toBeVisible();
    expect(server.devices.size).toBe(0);
    await expect(messages.button("Send a test")).toHaveCount(0);
  });

  /** What the browser is like, and what it says then. */
  const OBSTACLES: [string, (page: Page) => Promise<unknown>, RegExp][] = [
    [
      "a page that isn't secure",
      (page) =>
        page.addInitScript(() =>
          Object.defineProperty(window, "isSecureContext", { value: false }),
        ),
      /^Browsers only allow this on secure pages\./,
    ],
    [
      "a browser that can't do it",
      (page) =>
        page.addInitScript(() => {
          delete (window as { Notification?: unknown }).Notification;
        }),
      /^(This browser can't do that\.|On an iPhone or iPad, first add)/,
    ],
    [
      "somebody who doesn't want it",
      (page) =>
        page.addInitScript(() =>
          Object.defineProperty(Notification, "permission", {
            value: "denied",
          }),
        ),
      /^Notifications from Frigate are blocked in this browser\./,
    ],
  ];

  for (const [what, prepare, hint] of OBSTACLES) {
    test(`aren't possible with ${what}`, async ({ frigateApp }) => {
      await prepare(frigateApp.page);
      const messages = await openMessages(frigateApp);
      await messages.button("Set up Push notifications").click();
      await expect(messages.page.getByText(hint)).toBeVisible();
      // it would be no use
      await expect(messages.page.getByLabel("E-mail address")).toHaveCount(0);
      await expect(messages.button("Get messages on this device")).toHaveCount(
        0,
      );
    });
  }
});

test.describe("All messages together @high @mobile", () => {
  test("can be paused", async ({ frigateApp }) => {
    const server = withTelegram({ rules: [NIGHT] });
    const messages = await openMessages(frigateApp, server);
    const { page } = messages;
    const choose = async (name: string) => {
      await messages.button("Pause").click();
      await page.getByRole("menuitem", { name, exact: true }).click();
    };

    await choose("For an hour");
    await expect(
      page.getByText("Messages are paused until 15:00"),
    ).toBeVisible();
    await expect(
      page.getByText("What happens meanwhile isn't sent later."),
    ).toBeVisible();
    await expect(messages.button("Pause")).toHaveCount(0);
    expect(server.asked.pause.at(-1)).toEqual({
      ...{ is_paused: true, until: NOW + HOUR },
    });
    await messages.button("Resume").click();
    await expect(messages.button("Pause")).toBeVisible();
    expect(server.asked.pause.at(-1)?.is_paused).toBe(false);

    await choose("Until I turn them on again");
    await expect(
      page.getByText("Messages are paused", { exact: true }),
    ).toBeVisible();
    expect(server.asked.pause.at(-1)?.until).toBeNull();
    await messages.button("Resume").click();

    await choose("Until tomorrow, 08:00");
    await expect(
      page.getByText("Messages are paused until Jul 17, 08:00"),
    ).toBeVisible();
    await messages.button("Resume").click();

    // whoever is up at one doesn't mean the day after
    await page.clock.setFixedTime((NOW + 11 * HOUR) * 1000);
    await choose("Until the morning, 08:00");
    await expect(messages.button("Resume")).toBeVisible();
    expect(server.asked.pause.at(-1)?.until).toBe(NOW + 18 * HOUR);
  });

  test("can also be about problems with Frigate", async ({ frigateApp }) => {
    const server = withTelegram({});
    const messages = await openMessages(frigateApp, server);
    await expect(messages.chip("Send it to", "Telegram")).toHaveCount(0);
    await messages.switchOf("Tell me about problems, too").click();
    await messages.chip("Send it to", "Telegram").click();
    await expect(messages.chip("Send it to", "Telegram")).toBeEnabled();
    expect(server.settings.problems).toEqual({
      enabled: true,
      channels: ["push", "telegram"],
    });
  });

  test("are listed with what became of them", async ({ frigateApp }) => {
    const server = withTelegram({ rules: [NIGHT] });
    const waiting = delivery("webhook", {
      ...{ state: "waiting", trouble: "unreachable" },
    });
    const failed = delivery("discord", {
      ...{ state: "failed", trouble: "refused", detail: "Unknown Webhook" },
    });
    const quiet = delivery("push", { state: "suspended" });
    server.status.messages = [
      sent({ deliveries: [delivery("telegram"), waiting, failed, quiet] }),
      sent({ title: "Test", page: "", picture: "", time: NOW - 26 * HOUR }),
      ...[2, 3, 4, 5].map((days) => sent({ time: NOW - days * 24 * HOUR })),
    ];
    const messages = await openMessages(frigateApp, server);
    const { page } = messages;
    const items = page
      .getByRole("listitem")
      .filter({ hasText: "Person on camera Front Door at 13:00" });
    await expect(items).toHaveCount(5);
    await expect(items.first()).toContainText("Today, 13:00");
    await expect(items.nth(1)).toContainText("Yesterday, 12:00");
    await expect(items.first()).toContainText("TelegramSent");
    await expect(items.first()).toContainText("WebhookWaiting");
    await expect(items.first()).toContainText("DiscordNot sent");
    // nobody wants to get push notifications about this camera for a while
    await expect(items.first()).toContainText(
      "Push notificationsSuspended for this camera",
    );
    await expect(items.first()).toContainText(
      "Discord: It didn't accept the message. Check what's entered here. (Unknown Webhook)",
    );
    await expect(
      items.first().getByRole("link", { name: "Person at night" }),
    ).toHaveAttribute("href", server.status.messages[0].page);
    await expect(items.nth(1).getByRole("link")).toHaveCount(0);
    await messages.button("Show all 6").click();
    await expect(items).toHaveCount(6);
  });

  test("get a link as soon as Frigate knows its address", async ({
    frigateApp,
  }) => {
    const server = withTelegram({ rules: [NIGHT] });
    const messages = await openMessages(frigateApp, server);
    const { page } = messages;
    const hint = page.getByText("Messages don't have a link to Frigate yet");
    await expect(hint).toBeVisible();
    // nobody else gets anywhere with "localhost"
    await messages.button("Enter it").click();
    const address = page.getByLabel("Address of Frigate", { exact: true });
    await expect(address).toBeFocused();
    await address.fill("https://frigate.home.arpa");
    await address.press("Enter");
    await expect(hint).toHaveCount(0);
    expect(server.settings.address).toBe("https://frigate.home.arpa");
    await expect(address).toHaveValue("https://frigate.home.arpa");
  });

  test("go by the clock of the people at home", async ({ frigateApp }) => {
    const server = withTelegram({ timezone: "America/New_York" });
    const messages = await openMessages(frigateApp, server);
    const { page } = messages;
    await expect(
      page.getByText("The times of your rules are meant in America/New York."),
    ).toBeVisible();
    await messages.button("Change to Europe/Berlin").click();
    await expect(
      page.getByText("The times of your rules are meant in Europe/Berlin."),
    ).toBeVisible();
    await expect(messages.button("Change to Europe/Berlin")).toHaveCount(0);
    expect(server.settings.timezone).toBe(TIMEZONE);
  });

  test("are nothing for viewers", async ({ frigateApp }) => {
    const { page } = await openMessages(frigateApp, new MessageServer(), {
      profile: viewerProfile(),
    });
    await expect(page.getByText("Tell me when…")).toHaveCount(0);
    await expect(
      page.getByRole("heading", { name: /^UI settings$/i }).first(),
    ).toBeVisible();
  });
});

test.describe("The calculations behind the messages @high @mobile", () => {
  const camera = (
    name: string,
    { zones = [], track = ["person"], isOn = true } = {} as {
      zones?: string[];
      track?: string[];
      isOn?: boolean;
    },
  ) =>
    ({
      ...BASE_CONFIG.cameras.front_door,
      ...{ name, enabled: true, detect: { enabled: isOn } },
      objects: { track },
      zones: Object.fromEntries(zones.map((zone) => [zone, {}])),
    }) as unknown as CameraConfig;

  const CAMERAS = [
    camera("garage", { isOn: false }),
    camera("front", { zones: ["street", "path"], track: ["person", "car"] }),
    camera("back", { zones: ["path"] }),
  ];

  test("know the same usual settings as the server", () => {
    const { properties } = CONFIG_SCHEMA.$defs.MessageRuleConfig;
    const { channels, ...rule } = makeRule({});
    expect(Object.keys(properties).sort()).toEqual(
      Object.keys(makeRule({})).sort(),
    );
    expect(channels).toEqual(["push"]);

    for (const [key, value] of Object.entries(rule)) {
      if (Array.isArray(value)) {
        expect(value).toEqual([]);
      } else {
        expect(properties[key].default ?? "", key).toBe(value);
      }
    }

    expect(shorten(makeRule({ name: "All" }))).toEqual({ name: "All" });
    expect(
      shorten(makeRule({ name: "All", pause: 0, channels: ["ntfy"] })),
    ).toEqual({ name: "All", pause: 0, channels: ["ntfy"] });
  });

  test("know which part of the picture a rule is about", () => {
    const line = makeRule({ line: "0.1,0.2,0.3,0.4", cameras: ["front"] });
    const area = makeRule({ area: "0,0,1,0,1,1" });
    expect(placeKindOf(makeRule({}))).toBe("anywhere");
    expect(placeKindOf(makeRule({ zones: ["path"] }))).toBe("zones");
    expect(placeKindOf(line)).toBe("line");
    expect(placeKindOf(area)).toBe("area");
    expect(shapeOf(line)).toEqual({
      kind: "line",
      places: [
        [0.1, 0.2],
        [0.3, 0.4],
      ],
    });
    expect(shapeOf(area)?.places).toHaveLength(3);
    expect(shapeOf(makeRule({ line: "nonsense" }))).toBeNull();

    // there and back
    const stays = makeRule({ stays: 60, zones: ["path"], direction: "left" });
    expect(withPlace(stays, { shape: shapeOf(line) })).toEqual({
      ...{ ...stays, zones: [], line: line.line },
      ...{ direction: "left", stays: 0 },
    });
    expect(withPlace(stays, { shape: shapeOf(area) })).toEqual({
      ...{ ...stays, zones: [], area: area.area },
      direction: "any",
    });
    expect(withPlace(line, { zones: ["path"] })).toMatchObject({
      ...{ line: "", zones: ["path"] },
    });
  });

  test("take what belongs to another camera away", () => {
    const line = makeRule({ line: "0.1,0.2,0.3,0.4", cameras: ["front"] });
    expect(withCameras(line, ["front"], CAMERAS).line).toBe(line.line);
    expect(withCameras(line, ["back"], CAMERAS)).toMatchObject({
      ...{ cameras: ["back"], line: "" },
    });
    const zones = makeRule({ zones: ["street", "path"], cameras: ["front"] });
    expect(withCameras(zones, ["back"], CAMERAS).zones).toEqual(["path"]);
    expect(withCameras(zones, [], CAMERAS).zones).toEqual(["street", "path"]);

    // the first one can't see anybody
    expect(pickCamera(makeRule({}), CAMERAS)).toBe("front");
    expect(pickCamera(makeRule({ cameras: ["garage"] }), CAMERAS)).toBe(
      "garage",
    );
    expect(pickCamera(makeRule({}), [])).toBeUndefined();
  });

  test("find out what a rule still needs", () => {
    const rule = makeRule({ cameras: ["front"] });
    expect(findMissing(rule, "anywhere")).toBeNull();
    expect(findMissing(rule, "zones")).toBe("zones");
    expect(findMissing(rule, "line")).toBe("shape");
    expect(findMissing(makeRule({}), "line")).toBe("camera");
    expect(findMissing(makeRule({ area: "0,0,1,0,1,1" }), "area")).toBe(
      "camera",
    );
    expect(findMissing({ ...rule, start: "22:00" }, "anywhere")).toBe("time");
    expect(findMissing({ ...rule, end: "06:00" }, "anywhere")).toBe("time");
    const always = { start: "06:00", end: "06:00" };
    expect(findMissing({ ...rule, ...always }, "anywhere")).toBe("time");
    // how could anybody tell when nobody came?
    expect(findMissing({ ...rule, nobody: true }, "anywhere")).toBe("time");
    expect(findMissing({ ...rule, channels: [] }, "anywhere")).toBe("channel");
  });

  test("find out why a rule doesn't work", () => {
    const { channels } = new MessageServer({ channels: TELEGRAM }).describe();
    const kindsOf = (changes: Parameters<typeof makeRule>[0]) =>
      findIssues(makeRule({ channels: ["telegram"], ...changes }), CAMERAS, {
        channels,
      } as Parameters<typeof findIssues>[2]).map(({ kind }) => kind);
    expect(kindsOf({})).toEqual([]);
    expect(kindsOf({ cameras: ["attic"] })).toEqual(["camera_gone"]);
    expect(kindsOf({ cameras: ["attic", "front"] })).toEqual(["camera_gone"]);
    expect(kindsOf({ zones: ["pool"] })).toEqual(["zone_gone"]);
    expect(kindsOf({ cameras: ["back"], zones: ["street"] })).toEqual([
      "zone_gone",
    ]);
    expect(kindsOf({ cameras: ["garage"] })).toEqual(["no_detection"]);
    expect(kindsOf({ cameras: ["back"], objects: ["car"] })).toEqual([
      "not_tracked",
    ]);
    expect(kindsOf({ objects: ["car"] })).toEqual([]);
    expect(kindsOf({ channels: [] })).toEqual(["no_channel"]);
    expect(kindsOf({ channels: ["telegram", "slack", "push"] })).toEqual([
      ...["not_ready", "not_ready"],
    ]);
  });

  test("give each rule a name of its own", () => {
    expect(makeUnique("  Two   words ", [])).toBe("Two words");
    expect(makeUnique("Night", ["night"])).toBe("Night 2");
    expect(makeUnique("Night", ["Night", "Night 2"])).toBe("Night 3");
    const long = makeUnique("x".repeat(100), ["x".repeat(76)]);
    expect(long).toBe(`${"x".repeat(76)} 2`);
  });

  test("tell whether two rules are about the same", () => {
    const rule = makeRule({ ...LINE, objects: ["person", "car"] });
    const same = { ...rule, objects: ["car", "person"], start: "22:00" };
    expect(isAboutTheSame(rule, same)).toBe(true);
    expect(isAboutTheSame(rule, { ...rule, channels: [], pause: 0 })).toBe(
      true,
    );
    expect(isAboutTheSame(rule, { ...rule, direction: "left" })).toBe(false);
    expect(isAboutTheSame(rule, { ...rule, cameras: ["back"] })).toBe(false);
    expect(isAboutTheSame(rule, { ...rule, names: ["Sam"] })).toBe(false);
  });

  test("suggest what makes sense with the cameras", () => {
    const keysOf = (cameras: CameraConfig[]) =>
      getTemplates(cameras).map(({ key }) => key);
    expect(keysOf(CAMERAS)).toEqual([
      ...["night", "car", "stays", "line", "unusual", "nobody"],
    ]);
    expect(keysOf([CAMERAS[2]])).not.toContain("car");
    expect(keysOf([])).toEqual(["night", "stays", "nobody"]);
    const templates = getTemplates(CAMERAS);
    expect(templates[3].changes.cameras).toEqual(["front"]);
    // somebody who only tracks cats wants to know about those
    const cats = getTemplates([camera("home", { track: ["cat"] })]);
    expect(cats[0].changes.objects).toEqual([]);

    const status = new MessageServer({ channels: TELEGRAM }).describe();
    expect(getUsualChannels([], status)).toEqual(["telegram"]);
    expect(getUsualChannels([], undefined)).toEqual(["push"]);
    expect(
      getUsualChannels(
        [makeRule({ channels: ["ntfy"] }), makeRule({ channels: ["slack"] })],
        status,
      ),
    ).toEqual(["slack"]);
  });

  test("only write down what's special about a messenger", () => {
    const { ntfy } = new MessageServer().settings.channels;
    const values = readSettings(ntfy);
    expect(values).toEqual({ url: "https://ntfy.sh", topic: "", token: "" });
    expect(isComplete("ntfy", values)).toBe(false);
    expect(isComplete("ntfy", { ...values, topic: " " })).toBe(false);
    expect(isComplete("ntfy", { ...values, topic: "home" })).toBe(true);
    expect(isComplete("telegram", { bot_token: "123" })).toBe(false);
    expect(completeSettings("ntfy", { topic: "home", url: " " }).url).toBe(
      "https://ntfy.sh",
    );
    expect(writeSettings("ntfy", { ...values, topic: " home " })).toEqual({
      ...{ url: null, topic: "home", token: null },
    });
    expect(writeSettings("webhook", {})).toEqual({ url: null });

    const topics = Array.from({ length: 50 }, makeTopic);
    expect(new Set(topics).size).toBe(50);
    expect(topics.every((topic) => /^frigate-[a-z2-9]{16}$/.test(topic))).toBe(
      true,
    );
  });

  test("know when a time zone has to be written down", () => {
    const own = getOwnTimezone();
    const other = own === "Asia/Tokyo" ? "Europe/Berlin" : "Asia/Tokyo";
    const { settings } = new MessageServer();
    const status = (timezone: string) => ({
      ...new MessageServer().describe(),
      timezone,
    });
    expect(isSameTimezone("UTC", "Etc/UTC")).toBe(true);
    expect(isSameTimezone("Asia/Tokyo", "Europe/Berlin")).toBe(false);
    expect(isSameTimezone("Mars/Base", "Mars/Base")).toBe(true);
    expect(getNewTimezone(settings, status(other))).toBe(own);
    expect(getNewTimezone(settings, status(own))).toBe("");
    // somebody has chosen that one
    expect(getNewTimezone(settings, status(other), other)).toBe("");
    expect(
      getNewTimezone({ ...settings, timezone: other }, status(other)),
    ).toBe("");
    expect(getNewTimezone(settings, undefined)).toBe("");
  });

  test("know all days of the week", () => {
    expect(WEEKDAYS).toEqual(CONFIG_SCHEMA.$defs.WeekdayEnum.enum);
  });
});
