/**
 * Local mode -- HIGH tier.
 *
 * A promise that nothing goes to a service on the internet: the switch, who's blocked
 * with somebody's settings and who isn't, and that the rest of the app says the same.
 */

import { readFileSync } from "node:fs";
import { dirname, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import type { Page } from "@playwright/test";
import { expect, type FrigateApp, test } from "../../fixtures/frigate-test";
import {
  BASE_CONFIG,
  configFactory,
  type DeepPartial,
} from "../../fixtures/mock-data/config";
import { MessageServer, openMessages, TELEGRAM } from "../../helpers/messages";
import type { Connection } from "../../../src/types/localMode";

const __dirname = dirname(fileURLToPath(import.meta.url));
const CONFIG_SCHEMA = JSON.parse(
  readFileSync(
    resolve(__dirname, "../../fixtures/mock-data/config-schema.json"),
    "utf-8",
  ),
);

type Config = DeepPartial<typeof BASE_CONFIG>;

function connect(
  kind: Connection["kind"],
  is_blocked: boolean,
  others: Partial<Connection> = {},
): Connection {
  const nowhere = { name: null, pool: null, place: null, host: null };
  return { kind, is_blocked, ...nowhere, ...others };
}

const CLOUD = { place: "internet", host: "api.openai.com" } as const;
const HOME = { place: "home", host: "192.168.1.20" } as const;

/** A setup with some of everything. */
const CONNECTIONS: Connection[] = [
  connect("genai", true, { name: "writer", ...CLOUD }),
  connect("genai", true, { name: "big", pool: "talker", ...CLOUD }),
  connect("genai", true, { name: "bigger", pool: "talker", ...CLOUD }),
  connect("genai", false, { name: "home-pc", pool: "talker", ...HOME }),
  connect("mqtt", false, { ...HOME, host: "homeassistant.local" }),
  connect("telegram", true),
  connect("plus", true),
  connect("push", false),
  connect("version_check", false),
];

const CONFIG = {
  genai: {
    writer: { provider: "openai", roles: ["descriptions", "embeddings"] },
    talker: { provider: "router", roles: ["chat"] },
  },
} as Config;

/** The part of the server that local mode is about. */
class LocalServer {
  isOn = false;
  /** Null if the server doesn't answer. */
  connections: Connection[] | null = CONNECTIONS;
  /** Why it doesn't save anything. */
  refusal: string | null = null;
  readonly saved: unknown[] = [];

  constructor(private readonly config: Config = CONFIG) {}

  async open(app: FrigateApp, path = "/settings?page=localMode") {
    const { page } = app;
    const { config } = this;
    await app.installDefaults({ config, configSchema: CONFIG_SCHEMA });
    await page.route("**/api/config", (route) =>
      route.fulfill({
        json: configFactory({ ...config, local_mode: this.isOn }),
      }),
    );
    await page.route("**/api/config/raw_paths", (route) =>
      route.fulfill({ json: {} }),
    );
    await page.route("**/api/config/set", (route) => {
      if (this.refusal !== null) {
        const json = { success: false, message: this.refusal };
        return route.fulfill({ status: 400, json });
      }

      const body = route.request().postDataJSON();
      this.saved.push(body);
      this.isOn = body.config_data.local_mode ?? this.isOn;
      return route.fulfill({ json: { success: true } });
    });
    await page.route("**/api/local_mode", (route) =>
      route.fulfill(
        this.connections
          ? { json: { enabled: this.isOn, connections: this.connections } }
          : { status: 500 },
      ),
    );
    await app.goto(path);
    return page;
  }
}

const groupIn = (page: Page, name: string) =>
  page.getByRole("region", { name, exact: true });

/** Checks everything it says about each, one line below the other. */
async function expectLines(page: Page, group: string, lines: string[][]) {
  const items = groupIn(page, group).getByRole("listitem");
  await expect(items).toHaveCount(lines.length);
  const found = await items.evaluateAll((items) =>
    items.map((item) =>
      (item as HTMLElement).innerText.split("\n").filter((line) => line !== ""),
    ),
  );
  expect(found).toEqual(lines);
}

const switchIn = (page: Page) =>
  page.getByRole("switch", { name: "Local mode", exact: true });

test.describe("Local mode @high @mobile", () => {
  test("tells what it would block", async ({ frigateApp }) => {
    const page = await new LocalServer().open(frigateApp);
    await expect(switchIn(page)).not.toBeChecked();
    await expect(groupIn(page, "Would be blocked")).toBeVisible();

    await expectLines(page, "Would be blocked", [
      [
        "writer",
        "For descriptions and search",
        "On the internet (api.openai.com)",
      ],
      // the accounts at the same place are in one line
      [
        "talker",
        "For chat",
        "big and bigger: On the internet (api.openai.com)",
      ],
      ["Telegram", "For messages"],
      [
        "Frigate+",
        "Sending pictures for training. Your Frigate+ models keep working.",
      ],
    ]);
    await expectLines(page, "Would keep working", [
      [
        "Everything on this server",
        "Detection, recordings, live view, and recognizing faces and license plates",
      ],
      ["talker", "For chat", "home-pc: In your network (192.168.1.20)"],
      ["MQTT", "In your network (homeassistant.local)"],
      [
        "Push notifications",
        "They're encrypted, so only your devices can read them, and their pictures stay on this server.",
      ],
      ["Version check", "Only asks GitHub for the newest version"],
    ]);
  });

  test("can be turned on and off", async ({ frigateApp }) => {
    const server = new LocalServer();
    const page = await server.open(frigateApp);

    await switchIn(page).click();
    await expect(page.getByText("Local mode is on.")).toBeVisible();
    await expect(switchIn(page)).toBeChecked();
    await expect(groupIn(page, "Blocked")).toContainText("writer");
    await expect(groupIn(page, "Keeps working")).toContainText("home-pc");
    // it doesn't need a restart
    expect(server.saved).toEqual([
      { config_data: { local_mode: true }, requires_restart: 0 },
    ]);

    // its name is part of it, too
    await page.getByText("Local mode", { exact: true }).last().click();
    await expect(page.getByText("Local mode is off.")).toBeVisible();
    await expect(switchIn(page)).not.toBeChecked();
    await expect(groupIn(page, "Would be blocked")).toBeVisible();
  });

  test("stays as it is if that can't be saved", async ({ frigateApp }) => {
    const server = new LocalServer();
    server.refusal = "The file is read-only";
    const page = await server.open(frigateApp);

    await switchIn(page).click();
    await expect(
      page.getByText("Couldn't save this: The file is read-only"),
    ).toBeVisible();
    await expect(switchIn(page)).not.toBeChecked();
    await expect(switchIn(page)).toBeEnabled();
  });

  test("has nothing to block at home", async ({ frigateApp }) => {
    const server = new LocalServer();
    server.connections = CONNECTIONS.filter(({ is_blocked }) => !is_blocked);
    const page = await server.open(frigateApp);

    await expectLines(page, "Would be blocked", [
      ["Nothing that you've set up needs to be blocked."],
    ]);
  });

  test("tells what a detector on another computer does", async ({
    frigateApp,
  }) => {
    const server = new LocalServer();
    const rented = { place: "internet", host: "gpu.example.com" } as const;
    server.connections = [
      connect("detector", false, HOME),
      connect("detector", true, rented),
    ];
    const page = await server.open(frigateApp);

    await expect(groupIn(page, "Would be blocked")).toBeVisible();
    await expectLines(page, "Would be blocked", [
      [
        "Detector",
        "Without it, the server finds nothing on the cameras that use it.",
        "On the internet (gpu.example.com)",
      ],
    ]);
    await expectLines(page, "Would keep working", [
      [
        "Everything on this server",
        "Recordings, live view, and recognizing faces and license plates",
      ],
      [
        "Detector",
        "Finds people, cars, and more in your cameras' pictures",
        "In your network (192.168.1.20)",
      ],
    ]);
  });

  test("says why it blocks what nobody can find", async ({ frigateApp }) => {
    const server = new LocalServer({
      genai: { writer: { provider: "ollama", roles: [] } },
    } as Config);
    const unknown = { place: "unknown" } as const;
    server.connections = [
      connect("genai", true, { name: "writer", ...unknown }),
      connect("mqtt", true, { ...unknown, host: "broker.lan" }),
    ];
    const page = await server.open(frigateApp);

    await expect(groupIn(page, "Would be blocked")).toBeVisible();
    await expectLines(page, "Would be blocked", [
      ["writer", "Has no address, so it counts as the internet"],
      ["MQTT", "broker.lan can't be found, so it counts as the internet"],
    ]);
  });

  test("leads to the settings of each", async ({ frigateApp }) => {
    const page = await new LocalServer().open(frigateApp);
    await groupIn(page, "Would keep working")
      .getByRole("link", { name: "MQTT", exact: true })
      .click();
    await expect(page.getByLabel("MQTT host")).toBeVisible();
  });

  test("can be found on its own page of the guides", async ({ frigateApp }) => {
    const page = await new LocalServer().open(frigateApp);
    await expect(
      page.getByRole("link", { name: "Read the documentation" }),
    ).toHaveAttribute("href", /\/guides\/local-mode$/);
  });
});

test.describe("Local mode without an answer @high @mobile", () => {
  test.use({ expectedErrors: [/local_mode|500/] });

  test("the switch still works", async ({ frigateApp }) => {
    const server = new LocalServer();
    server.connections = null;
    const page = await server.open(frigateApp);

    await expect(
      page.getByText(
        "The server doesn't answer, so this can't be shown right now.",
      ),
    ).toBeVisible();
    await switchIn(page).click();
    await expect(switchIn(page)).toBeChecked();
  });
});

test.describe("The rest of the settings in local mode @high @mobile", () => {
  /** Open one of the other pages, with local mode on. */
  async function openWith(app: FrigateApp, page: string, config: Config) {
    const server = new LocalServer(config);
    server.isOn = true;
    return await server.open(app, `/settings?page=${page}`);
  }

  const PROVIDER = { provider: "openai", model: "gpt", roles: [] };

  const useDetector = (...devices: string[]) => ({
    models: [{ ...BASE_CONFIG.models[0], devices }],
  });

  for (const { name, page, config, note, off } of [
    {
      name: "detectors",
      page: "systemDetectorsAndModel",
      config: useDetector("zmq:tcp://gpu.example.com:5555"),
      // it runs on the server
      off: useDetector("zmq:ipc:///tmp/cache/zmq_detector"),
      note: "Local mode is on, so only detectors in your own network are used.",
    },
    {
      name: "AI providers",
      page: "integrationGenerativeAi",
      config: { genai: { writer: PROVIDER } },
      note: "Local mode is on, so only models in your own network are used.",
    },
    {
      name: "a provider for search",
      page: "integrationSemanticSearch",
      config: {
        genai: { writer: { ...PROVIDER, roles: ["embeddings"] } },
        semantic_search: { enabled: true, model: "writer" },
      },
      // this one runs on the server
      off: { semantic_search: { enabled: true, model: "jinav1" } },
      note: "Local mode is on, so this provider is only used if it's in your own network.",
    },
    {
      name: "a provider for transcription",
      page: "integrationAudioTranscription",
      config: {
        genai: { writer: { ...PROVIDER, roles: ["transcribe"] } },
        audio_transcription: { enabled: true, model: "writer" },
      },
      off: { audio_transcription: { enabled: true, model: "whisper" } },
      note: "Local mode is on, so this provider is only used if it's in your own network.",
    },
    {
      name: "MQTT",
      page: "systemMqtt",
      config: { mqtt: { enabled: true } },
      off: { mqtt: { enabled: false } },
      note: "Local mode is on, so only a broker in your own network is used.",
    },
    {
      name: "the usage report",
      page: "systemTelemetry",
      config: { telemetry: { analytics: true } },
      off: { telemetry: { analytics: false } },
      note: "Local mode is on, so the daily report isn't sent.",
    },
    {
      name: "Frigate+",
      page: "frigateplus",
      config: { plus: { enabled: true } },
      off: { plus: { enabled: false } },
      note: "Local mode is on, so no pictures are sent to Frigate+. Its models keep working.",
    },
  ] as {
    name: string;
    page: string;
    config: Config;
    off?: Config;
    note: string;
  }[]) {
    test(`says what it means for ${name}`, async ({ frigateApp }) => {
      const opened = await openWith(frigateApp, page, config);
      await expect(opened.getByText(note)).toBeVisible();

      if (off) {
        await openWith(frigateApp, page, off);
        await expect(
          opened.getByRole("main").or(opened.locator("#pageRoot")).first(),
        ).toBeVisible();
        await expect(opened.getByText(note)).toHaveCount(0);
      }
    });
  }

  test("what happens on the server isn't locked", async ({ frigateApp }) => {
    const server = new LocalServer();
    server.isOn = true;
    const page = await server.open(frigateApp, "/settings");
    await page.getByRole("button", { name: /^Detection/ }).click();
    await page.getByRole("button", { name: "Recognize people" }).click();
    await page.getByRole("radio", { name: "The server itself" }).click();
    await expect(
      page.getByRole("switch", { name: "Enable face recognition" }),
    ).toBeEnabled();
  });
});

test.describe("Pictures for Frigate+ in local mode @high @mobile", () => {
  /** Open what was found, and look at the first one. */
  async function openFirst(app: FrigateApp, isLocal: boolean) {
    await app.installDefaults({
      config: { plus: { enabled: true }, local_mode: isLocal },
    });
    await app.goto("/explore?labels=person");
    await app.page.locator("[data-start]").first().click();
    // a dialog, or a page of its own on phones
    await expect(
      app.page.getByText("A person walking toward the front door"),
    ).toBeVisible();
  }

  test("aren't asked for", async ({ frigateApp }) => {
    const question = frigateApp.page.getByText("Submit To Frigate+");
    await openFirst(frigateApp, false);
    await expect(question).toBeVisible();

    await openFirst(frigateApp, true);
    await expect(question).toHaveCount(0);
  });
});

test.describe("Channels in local mode @high @mobile", () => {
  test("the blocked ones say so", async ({ frigateApp }) => {
    const server = new MessageServer(
      {
        channels: { ...TELEGRAM, ntfy: { topic: "home" } },
        rules: [
          { name: "Both", channels: ["telegram", "ntfy"] },
          { name: "One", channels: ["telegram"] },
        ],
        problems: { enabled: true, channels: ["telegram"] },
      },
      { local_mode: true },
    );
    server.channels.telegram = { is_blocked: true };
    const messages = await openMessages(frigateApp, server);
    const { page } = messages;

    const blocked = page.getByText(
      "Local mode is on, so nothing is sent there.",
    );
    await expect(blocked).toHaveCount(1);
    await expect(
      page.getByRole("link", { name: "Open local mode" }),
    ).toHaveAttribute("href", "/settings?page=localMode");

    // a rule only has a problem if nobody gets its messages any more
    const nowhere = "Local mode is on, so it isn't sent anywhere.";
    await expect(page.getByRole("button", { name: /^One/ })).toContainText(
      nowhere,
    );
    await expect(page.getByRole("button", { name: /^Both/ })).not.toContainText(
      nowhere,
    );

    // below the messages about Frigate itself
    const hint = page.getByText("Blocked by local mode: Telegram");
    await expect(hint).toHaveCount(1);
    await messages.chip("Send it to", "Telegram").click();
    await expect(hint).toHaveCount(0);

    await page.getByRole("button", { name: /^Both/ }).click();
    await expect(hint).toBeVisible();
  });
});
