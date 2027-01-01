/** Plays the server for the page that sorts out who finds the objects. */
import { readFileSync } from "node:fs";
import type { Page } from "@playwright/test";
import type { FrigateApp } from "../fixtures/frigate-test";
import { configFactory } from "../fixtures/mock-data/config";
import type { WhoDetects } from "../../src/hooks/use-who-detects";
import type { Source } from "../../src/lib/who-detects/plan";
import type { ServerTrial } from "../../src/lib/who-detects/results";
import type { ModalAccount, ModalState } from "../../src/types/modal";
import { PLACEHOLDER_PNG } from "./api-mocker";
import { keepModel, openPage } from "./device-detection";

const CONFIG_SCHEMA = JSON.parse(
  readFileSync("e2e/fixtures/mock-data/config-schema.json", "utf-8"),
);

type Section = Record<string, unknown>;
type ConfigData = {
  browser_detection?: Section;
  modal?: Section;
  smooth_video?: Section;
  second_look?: Section;
};

const PEOPLE: WhoDetects["people"] = [
  [0, 0.12, 0.5, 1],
  [0.5, 0.02, 1, 1],
];

export const ACCOUNT: ModalAccount = {
  name: "home",
  enabled: true,
  has_login: true,
  workspace: "home",
  is_ready: true,
  is_outdated: false,
  limit: 30,
  spent: 11.2,
  spent_today: 0.4,
  seconds_left_today: 3600,
  checked_at: 1,
  billed: 11,
  problem: null,
  setup: null,
};

const MODAL: ModalState = {
  enabled: true,
  is_blocked: false,
  is_count_lost: false,
  phase: "asleep",
  account: null,
  gpu: "T4",
  is_watched: false,
  price_per_hour: 0.88,
  renews_at: Date.UTC(2030, 1, 1) / 1000,
  daily_limit: null,
  spent_today: ACCOUNT.spent_today,
  seconds_today: 5000,
  batch_pause: 7000,
  problem: null,
  paused_until: null,
  live: null,
  accounts: [ACCOUNT],
  batch: null,
  is_batch_wanted: false,
  is_saving: false,
  next_batch: null,
  batches: [],
  listening: {
    enabled: false,
    phase: "asleep",
    recordings: 0,
    sounds: 0,
    spent: 0,
    problem: null,
    paused_until: null,
  },
};

/** @param count How many of the people it finds */
const makeWorker = (count: number) => `
  self.onmessage = ({ data }) => {
    if (data.type === "load") {
      const device = data.device === "gpu"
        ? { kind: "gpu", vendor: "nvidia", half: false, size: null, deviation: null }
        : { kind: "cpu", vendor: null, half: false, size: null, deviation: null };
      self.postMessage({ type: "loaded", device });
    } else {
      const detections = ${JSON.stringify(PEOPLE)}
        .slice(0, ${count})
        .map((box) => ({ label: "person", score: 0.8, box }));
      self.postMessage({ type: "detected", id: data.id, detections, runTime: 8 });
    }
  };
`;

const BROKEN_WORKER = `
  self.onmessage = () =>
    self.postMessage({ type: "load-failed", failure: "load", message: "No model" });
`;

export function trialOf(changes: Partial<ServerTrial> = {}): ServerTrial {
  return {
    state: "done",
    started_at: 1,
    found: PEOPLE.map((box) => ["person", 0.9, box]),
    took: 21,
    cores: null,
    problem: null,
    message: "",
    ...changes,
  };
}

export class FakeWho {
  /** What stands in the config file, without what is as usual. */
  file: Required<ConfigData> = {
    browser_detection: {},
    modal: {},
    smooth_video: {},
    second_look: {},
  };
  /** What else is different from the usual config. */
  settings: Parameters<typeof configFactory>[0] = {};
  puts: { requires_restart: number; config_data: ConfigData }[] = [];
  tests: string[] = [];
  /** What comes out if the server, or a GPU at Modal, is tested. */
  results: Record<"modal" | "server", ServerTrial> = {
    modal: trialOf({ took: 96 }),
    server: trialOf(),
  };
  trials: Record<"modal" | "server", ServerTrial | null> = {
    modal: null,
    server: null,
  };
  accounts: ModalAccount[] = [ACCOUNT];
  /** Whether the server detected when it was started. */
  isServerOn = true;
  missing: string[] = [];
  isLocal = false;
  /** How many people this device finds, null if it can't look at all. */
  deviceFinds: number | null = 2;
  hasFailed = false;

  get works() {
    return {
      enabled: true,
      save: true,
      on_server: true,
      order: ["modal", "device", "server"] as Source[],
      ...this.file.browser_detection,
    };
  }

  private get who(): WhoDetects {
    return {
      order: this.works.order,
      people: PEOPLE,
      server: {
        is_on: this.isServerOn,
        will_be_on: this.works.on_server,
        cores: 2,
        missing: this.missing,
        trial: this.trials.server,
      },
      modal: { trial: this.trials.modal },
    };
  }

  async install(page: Page) {
    await page.route("**/api/config", (route) =>
      route.fulfill({ json: this.config }),
    );
    await page.route("**/api/config/schema.json", (route) =>
      route.fulfill({ json: CONFIG_SCHEMA }),
    );
    await page.route("**/api/modal", (route) =>
      route.fulfill({ json: { ...MODAL, accounts: this.accounts } }),
    );
    await page.route("**/api/browser_detection/who", (route) =>
      this.hasFailed
        ? route.fulfill({ status: 500, json: {} })
        : route.fulfill({ json: this.who }),
    );
    await page.route("**/api/browser_detection/test_picture", (route) =>
      route.fulfill({ contentType: "image/png", body: PLACEHOLDER_PNG }),
    );
    await page.route("**/api/browser_detection/test/*", async (route) => {
      const source = route.request().url().split("/").pop() as
        "modal" | "server";
      this.tests.push(source);
      this.trials[source] = trialOf({
        state: "starting",
        found: [],
        took: null,
      });
      setTimeout(() => (this.trials[source] = this.results[source]), 700);
      await route.fulfill({ json: { success: true } });
    });
    await page.route("**/api/config/set", async (route) => {
      const put = route.request().postDataJSON();
      this.puts.push({
        requires_restart: put.requires_restart,
        config_data: put.config_data,
      });
      const undo: ConfigData = {};

      for (const [name, changes] of Object.entries(
        put.config_data as ConfigData,
      )) {
        const section = this.file[name as keyof ConfigData];
        undo[name as keyof ConfigData] = Object.fromEntries(
          Object.keys(changes).map((key) => [key, section[key] ?? null]),
        );

        for (const [key, value] of Object.entries(changes)) {
          if (value === null) {
            delete section[key];
          } else {
            section[key] = value;
          }
        }
      }

      await route.fulfill({ json: { success: true, undo } });
    });
  }

  /** The usual config of the tests, with what's in the file now. */
  private get config() {
    return {
      ...configFactory(this.settings),
      local_mode: this.isLocal,
      browser_detection: this.works,
      second_look: {
        enabled: true,
        days: 7,
        kaggle: { enabled: false },
        ...this.file.second_look,
      },
      smooth_video: {
        enabled: true,
        by_default: false,
        ...this.file.smooth_video,
      },
      modal: {
        enabled: true,
        live: true,
        unwatched: false,
        recordings: true,
        ...this.file.modal,
      },
    };
  }

  async open(app: FrigateApp, address = "whoDetects") {
    await keepModel(app.page);
    await openPage(app, `/settings?page=${address}`, {
      worker:
        this.deviceFinds === null
          ? BROKEN_WORKER
          : makeWorker(this.deviceFinds),
      mock: (page) => this.install(page),
    });
    const { page } = app;
    const row = (source: Source) => page.locator(`[data-source="${source}"]`);
    return {
      page,
      row,
      plan: page.locator("dl").filter({ hasText: "While somebody watches" }),
      order: () =>
        page
          .locator("[data-source]")
          .evaluateAll((rows) =>
            rows.map((row) => (row as HTMLElement).dataset.source),
          ),
      press: (source: Source, name: string) =>
        row(source).getByRole("button", { name, exact: true }).click(),
    };
  }
}
