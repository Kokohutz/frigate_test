/** A home where Frigate tells people what happens, through messengers of all kinds. */
import type { Page, Route } from "@playwright/test";
import type { FrigateApp } from "../fixtures/frigate-test";
import {
  type BASE_CONFIG,
  configFactory,
  deepMerge,
  type DeepPartial,
} from "../fixtures/mock-data/config";
import type { UserProfile } from "../fixtures/mock-data/profile";
import type { MessagesChanges } from "../../src/hooks/use-messages";
import type { SavedObjectAnswer } from "../../src/lib/browser-detection/identify";
import { REDACTED_CREDENTIAL_SENTINEL } from "../../src/lib/const";
import { makeRule } from "../../src/lib/messages/rules";
import type { Place } from "../../src/lib/paths/way";
import type {
  Channel,
  ChannelSettings,
  ChannelStatus,
  ChatsAnswer,
  MessageRule,
  MessagesConfig,
  MessagesStatus,
  MessengerChannel,
  RulePreview,
  SentMessage,
  TestAnswer,
} from "../../src/types/messages";
import type { RecognitionState } from "../../src/types/people";
import type { PlatesState } from "../../src/types/plates";
import type { SoundsState } from "../../src/types/sounds";
import { PLACEHOLDER_PNG } from "./api-mocker";
import { dragOn } from "./drag";
import { CONFIG_SCHEMA } from "./second-disk";

const HOUR = 3600;
const DAY = 24 * HOUR;

/** A Thursday, at noon in UTC. */
export const NOW = Date.UTC(2026, 6, 16, 12) / 1000;

export const TIMEZONE = "Europe/Berlin";

/** What each messenger can't do without. */
const NEEDED: Record<MessengerChannel, string[]> = {
  telegram: ["bot_token", "chat_id"],
  discord: ["webhook_url"],
  slack: ["webhook_url"],
  ntfy: ["topic"],
  webhook: ["url"],
};

/** What the server only tells that there is. */
const SECRETS = ["bot_token", "webhook_url", "topic", "token"];

/** What nobody has set yet. */
const NOTHING: MessagesConfig = {
  rules: [],
  problems: { enabled: false, channels: ["push"] },
  channels: {
    telegram: { bot_token: null, chat_id: null },
    discord: { webhook_url: null },
    slack: { webhook_url: null },
    ntfy: { url: "https://ntfy.sh", topic: null, token: null },
    webhook: { url: null },
  },
  address: "",
  timezone: "",
};

/** What Telegram needs is there already. */
export const TELEGRAM = {
  telegram: { bot_token: REDACTED_CREDENTIAL_SENTINEL, chat_id: "4711" },
};

/** Two cameras that look for people, and one that only records. */
const HOME: DeepPartial<typeof BASE_CONFIG> = {
  ui: { time_format: "24hour" },
  cameras: {
    front_door: {
      detect: { enabled: true },
      objects: { track: ["person", "car"] },
      record: { enabled: true },
      ui: { order: 0 },
      zones: {
        walkway: {
          friendly_name: "Walkway",
          enabled: true,
          coordinates: "0.3,0.4,0.7,0.4,0.7,0.9,0.3,0.9",
          inertia: 3,
          loitering_time: 0,
          objects: [],
          filters: {},
          color: [128, 128, 0],
        },
      },
    },
    backyard: { detect: { enabled: true }, ui: { order: 1 } },
    garage: { ui: { order: 2 } },
  },
};

/** What a rule would have told: more and more from day to day. */
export function somePreview(changes: Partial<RulePreview> = {}): RulePreview {
  const days = Array.from({ length: 7 }, (_, i) => ({
    date: new Date((NOW - (6 - i) * DAY) * 1000).toISOString().slice(0, 10),
    found: 2 * i,
    messages: i,
  }));

  return {
    since: NOW - 7 * DAY,
    known_since: NOW - 30 * DAY,
    days,
    count: 21,
    messages: Array.from({ length: 6 }, (_, i) => ({
      time: NOW - i * HOUR,
      id: `person-${i}`,
      camera: "front_door",
      label: "person",
      name: null,
      plate: null,
      text: `Person at ${14 - i}:00`,
    })),
    ...changes,
  };
}

/** A message that has arrived. */
export function sent(changes: Partial<SentMessage> = {}): SentMessage {
  const time = changes.time ?? NOW - HOUR;

  return {
    id: `${time}-abc`,
    title: "Person at night",
    text: "Person on camera Front Door at 13:00",
    time,
    kind: "rule",
    camera: "front_door",
    picture: `/clips/messages/front_door/${time}-abc.jpg`,
    page: `/moment?camera=front_door&time=${time}&id=somebody`,
    deliveries: [delivery("telegram")],
    ...changes,
  };
}

export function delivery(
  channel: Channel,
  changes: Partial<SentMessage["deliveries"][number]> = {},
): SentMessage["deliveries"][number] {
  return {
    ...{ channel, state: "sent", since: NOW - HOUR, tried: NOW - HOUR },
    ...{ trouble: null, detail: "" },
    ...changes,
  };
}

type Setup = {
  /** What's left out is as usual. */
  rules?: Partial<MessageRule>[];
  channels?: DeepPartial<MessagesConfig["channels"]>;
} & Partial<Omit<MessagesConfig, "rules" | "channels">>;

/** Everything that the server was asked for, except to save something. */
type Asked = {
  preview: { rule: MessageRule; timezone: string }[];
  test: { channel: Channel; settings: ChannelSettings }[];
  chats: { bot_token: string }[];
  pause: { is_paused: boolean; until: number | null }[];
  objects: string[];
};

/** Plays the part of the server that sends messages. */
export class MessageServer {
  settings: MessagesConfig;
  /** What's always the same unless a test changes it. */
  status: Partial<MessagesStatus> = {};
  readonly channels: Partial<Record<Channel, Partial<ChannelStatus>>> = {};
  /** The browsers that get messages. */
  readonly devices = new Set<string>();

  /** All the settings that were saved. */
  readonly saved: Record<string, unknown>[] = [];
  readonly asked: Asked = {
    ...{ preview: [], test: [], chats: [], pause: [], objects: [] },
  };

  /** Why it doesn't save anything. */
  refusal: string | null = null;
  preview: RulePreview | null = somePreview();
  /** What comes out when a channel is tried. */
  answer: TestAnswer = { success: true };
  chats: ChatsAnswer = {
    ...{ success: true, bot: "our_frigate_bot" },
    chats: [{ id: "4711", name: "Sam" }],
  };
  /** Who went through the pictures today. */
  objects: SavedObjectAnswer[] = [];
  /** Which cameras send sound, as far as that's known. */
  microphones: SoundsState["microphones"] = {};

  constructor(
    { rules = [], channels, ...others }: Setup = {},
    private config: DeepPartial<typeof BASE_CONFIG> = {},
  ) {
    this.settings = {
      ...structuredClone(NOTHING),
      ...others,
      rules: rules.map(makeRule),
      channels: deepMerge(structuredClone(NOTHING.channels), channels),
    };
  }

  /** The one rule there is. */
  get rule(): MessageRule {
    return this.settings.rules[0];
  }

  describe(): MessagesStatus {
    const nothing = {
      ...{ is_blocked: false, waiting: 0 },
      ...{ problem: null, last_sent: null },
    };
    const channels = Object.fromEntries(
      Object.entries(NEEDED).map(([channel, keys]) => {
        const settings = this.settings.channels[
          channel as MessengerChannel
        ] as ChannelSettings;
        const is_ready = keys.every((key) => settings[key]);
        const others = this.channels[channel as Channel];
        return [channel, { ...nothing, is_ready, ...others }];
      }),
    ) as Record<MessengerChannel, ChannelStatus>;
    const push = {
      ...{ ...nothing, is_ready: this.devices.size > 0 },
      ...this.channels.push,
    };

    return {
      channels: { push, ...channels },
      devices: this.devices.size,
      messages: [],
      is_paused: false,
      paused_until: null,
      timezone: this.settings.timezone || TIMEZONE,
      ...this.status,
    };
  }

  private save({ rules, channels = {}, ...others }: MessagesChanges) {
    Object.assign(this.settings, others);

    if (rules) {
      this.settings.rules = rules.map(makeRule);
    }

    for (const [name, values] of Object.entries(channels)) {
      const usual = NOTHING.channels[name as MessengerChannel];
      const known = Object.entries(
        values ?? Object.fromEntries(Object.keys(usual).map((k) => [k, null])),
      ).map(([key, value]) => {
        const isSecret = SECRETS.includes(key) || name === "webhook";
        return [
          key,
          value === null
            ? usual[key as keyof typeof usual]
            : isSecret
              ? REDACTED_CREDENTIAL_SENTINEL
              : value,
        ];
      });
      Object.assign(
        this.settings.channels[name as MessengerChannel],
        Object.fromEntries(known),
      );
    }
  }

  async install(page: Page) {
    const bodyOf = (route: Route) => route.request().postDataJSON();
    const answer = (
      path: string,
      handle: (body: ReturnType<typeof bodyOf>) => unknown,
    ) =>
      page.route(`**/api/${path}`, async (route) => {
        const json = handle(bodyOf(route));
        await route.fulfill(json === null ? { status: 500 } : { json });
      });

    await answer("config", () =>
      configFactory(
        deepMerge(HOME, { ...this.config, messages: this.settings }),
      ),
    );
    await answer("config/raw_paths", () => ({}));
    await page.route("**/api/config/set", async (route) => {
      if (this.refusal !== null) {
        const json = { success: false, message: this.refusal };
        await route.fulfill({ status: 400, json });
        return;
      }

      const { config_data } = bodyOf(route);
      const {
        messages = {},
        notifications = {},
        assistants = {},
      } = config_data;
      this.saved.push(config_data);
      this.save(messages);
      this.config = deepMerge(this.config, { notifications, assistants });
      await route.fulfill({ json: { success: true } });
    });

    await answer("sounds", () => ({
      ...{ enabled: true, available: true, waiting: 0 },
      ...{ active: [], lent: 0, microphones: this.microphones },
    }));
    await answer("messages", () => this.describe());
    await answer("messages/preview", (body) => {
      this.asked.preview.push(body);
      return this.preview;
    });
    await answer("messages/test", (body) => {
      this.asked.test.push(body);
      return this.answer;
    });
    await answer("messages/telegram/chats", (body) => {
      this.asked.chats.push(body);
      return this.chats;
    });
    await answer("messages/pause", (body) => {
      this.asked.pause.push(body);
      const { is_paused, until } = body;
      Object.assign(this.status, { is_paused, paused_until: until });
      return this.describe();
    });

    await answer("notifications/pubkey", () => "a-key");
    await answer("notifications/register", ({ sub }) => {
      this.devices.add(sub.endpoint);
      return { success: true };
    });
    await answer("notifications/registered", ({ endpoint }) => ({
      registered: this.devices.has(endpoint),
    }));
    await answer("notifications/unregister", ({ endpoint }) => {
      this.devices.delete(endpoint);
      return { success: true };
    });

    await page.route("**/api/*/latest.webp**", (route) =>
      route.fulfill({ contentType: "image/png", body: PLACEHOLDER_PNG }),
    );
    await page.route("**/api/*/objects?**", async (route) => {
      const { pathname } = new URL(route.request().url());
      this.asked.objects.push(pathname.split("/").at(-2)!);
      await route.fulfill({ json: this.objects });
    });
  }
}

/** The page of the settings that's all about messages. */
export class MessagesPage {
  constructor(
    readonly app: FrigateApp,
    readonly server: MessageServer,
  ) {}

  get page() {
    return this.app.page;
  }

  rule(name: string) {
    return this.page.locator(`button[data-rule="${name}"]`);
  }

  /** Turns a rule on and off. */
  switchOf(name: string) {
    return this.page.getByRole("switch", { name, exact: true });
  }

  button(name: string) {
    return this.page.getByRole("button", { name, exact: true });
  }

  /** One of several things of which only one can be chosen. */
  option(group: string, name: string) {
    return this.page
      .getByRole("radiogroup", { name: group, exact: true })
      .getByRole("radio", { name, exact: true });
  }

  /** One of several things of which any number can be chosen. */
  chip(group: string, name: string) {
    return this.page
      .getByRole("toolbar", { name: group, exact: true })
      .getByRole("button", { name, exact: true });
  }

  get nameField() {
    return this.page.getByRole("textbox", { name: "Name", exact: true });
  }

  /** What it would have sent, beside the form. */
  get preview() {
    return this.page.getByRole("complementary", {
      name: "What it would have sent",
    });
  }

  /** Something on the picture that can be moved. */
  handle(name: string) {
    return this.page.getByRole("slider", { name, exact: true });
  }

  /** Drag something from one place in the picture to another. */
  drag(from: Place, to: Place) {
    const picture = this.page.locator('img[src*="latest.webp"]');
    return dragOn(this.app, picture, from, to);
  }
}

type OpenOptions = {
  path?: string;
  profile?: UserProfile;
  recognition?: RecognitionState;
  plates?: Partial<PlatesState>;
};

/** Open a page of the app that has to do with messages. */
export async function openMessages(
  app: FrigateApp,
  server: MessageServer = new MessageServer(),
  { path = "/settings?page=messages", ...mocks }: OpenOptions = {},
): Promise<MessagesPage> {
  await app.page.clock.setFixedTime(NOW * 1000);
  await app.installDefaults({ ...mocks, configSchema: CONFIG_SCHEMA });
  await server.install(app.page);
  await app.goto(path);
  return new MessagesPage(app, server);
}

/** A device that can get push messages, without the service that delivers them. */
export async function allowPush(page: Page) {
  await page.context().grantPermissions(["notifications"]);
  await page.addInitScript(() => {
    const KEY = "test-push-subscription";
    const endpoint = "https://push.example.com/this-device";
    const subscription = {
      endpoint,
      toJSON: () => ({ endpoint, keys: { p256dh: "p256dh", auth: "auth" } }),
      unsubscribe: async () => {
        localStorage.removeItem(KEY);
        return true;
      },
    } as unknown as PushSubscription;

    PushManager.prototype.subscribe = async () => {
      localStorage.setItem(KEY, "yes");
      return subscription;
    };
    PushManager.prototype.getSubscription = async () =>
      localStorage.getItem(KEY) ? subscription : null;
  });
}
