/** Plays the server for the settings builder, including the config file. */
import type { Locator, Page, Request } from "@playwright/test";
import { expect, type FrigateApp } from "../fixtures/frigate-test";
import { configFactory } from "../fixtures/mock-data/config";
import type { SavedSettings } from "../../src/lib/builder/cards";
import type { MessagesStatus, TestAnswer } from "../../src/types/messages";
import type { SoundsState } from "../../src/types/sounds";
import { statsFactory } from "../fixtures/mock-data/stats";
import { PLACEHOLDER_PNG } from "./api-mocker";
import { keepModel, openPage } from "./device-detection";

type Json = Record<string, unknown>;
type Saved = Json & { cameras: Record<string, Json> };

const isJson = (value: unknown): value is Json =>
  typeof value === "object" && value !== null && !Array.isArray(value);

/** Null takes something away, like on the server. */
function merge(target: Json, changes: Json): Json {
  const result = { ...target };

  for (const [key, value] of Object.entries(changes)) {
    const next = isJson(value)
      ? merge(isJson(target[key]) ? target[key] : {}, value)
      : value;

    // nothing empty is left behind
    if (next === null || (isJson(next) && Object.keys(next).length === 0)) {
      delete result[key];
    } else {
      result[key] = next;
    }
  }

  return result;
}

/** What has to be sent so that everything is as before. */
function undoOf(target: Json, changes: Json): Json {
  return Object.fromEntries(
    Object.entries(changes).map(([key, value]) => {
      const before = target[key];
      return [
        key,
        isJson(value)
          ? undoOf(isJson(before) ? before : {}, value)
          : (before ?? null),
      ];
    }),
  );
}

const LABELS = { 0: "person", 2: "car", 15: "cat", 16: "dog" };

export type Put = { config_data: Json; update_topics: string[] };

export class FakeBuilder {
  /** What stands in the config file. */
  file: Saved = { cameras: { front_door: {}, backyard: {}, garage: {} } };
  puts: Put[] = [];
  trials: string[] = [];
  /** The trials that were ended. */
  ended: string[] = [];
  tests: { channel: string; camera: string }[] = [];
  /** What this device finds in each picture. */
  found = ["car"];
  /** From where to where people went in the last day, as shares of the picture. */
  walks: [from: [number, number], to: [number, number]][] = [
    [
      [0.1, 0.8],
      [0.4, 0.8],
    ],
    [
      [0.15, 0.75],
      [0.4, 0.85],
    ],
  ];
  /** How much moved in which of the 256 cells. */
  movement: Record<string, number> = {};
  /** Whether each video of a camera has sound. */
  sound = [true];
  /** Whether the last recording of each camera had it, which may be a while ago. */
  microphones: SoundsState["microphones"] = {};
  /** Whether the cameras look for anything at all. */
  detects = true;
  /** MiB in ten seconds. */
  fileSize = 1;
  /** MiB. */
  free = 1_000_000;
  answer: (channel: string) => TestAnswer = () => ({ success: true });
  ready: string[] = ["telegram"];

  private config() {
    // it shares parts with what all other tests get
    const config = structuredClone(
      configFactory({
        browser_detection: { enabled: true, save: true },
      } as Parameters<typeof configFactory>[0]),
    ) as unknown as Saved & { models: Json[] };
    config.models[0].labelmap = LABELS;

    for (const camera of Object.values(config.cameras)) {
      camera.detect = { ...(camera.detect as Json), enabled: this.detects };
    }
    const { cameras, ...shared } = this.file;
    const merged = merge(config, shared) as Saved;

    for (const [name, camera] of Object.entries(config.cameras)) {
      // the shared settings count wherever a camera has none of its own
      const { objects = {}, record = {}, sounds = {} } = shared as Json;
      merged.cameras[name] = merge(
        merge(camera, { objects, record, sounds } as Json),
        cameras[name] ?? {},
      );
    }

    return merged;
  }

  private settings(): SavedSettings {
    const pick = (from: Json, keys: string[]) =>
      Object.fromEntries(
        keys.filter((key) => key in from).map((key) => [key, from[key]]),
      );
    return {
      shared: pick(this.file, ["objects", "record", "sounds"]),
      cameras: Object.fromEntries(
        Object.entries(this.file.cameras).map(([name, camera]) => [
          name,
          pick(camera, ["objects", "record", "sounds", "motion"]),
        ]),
      ),
    } as unknown as SavedSettings;
  }

  private status(): MessagesStatus {
    const channels = Object.fromEntries(
      ["push", "telegram", "discord", "slack", "ntfy", "webhook"].map(
        (channel) => [
          channel,
          { is_ready: this.ready.includes(channel), trouble: null },
        ],
      ),
    );
    return {
      channels,
      devices: 0,
      messages: [],
      is_paused: false,
      paused_until: null,
      timezone: "UTC",
    } as unknown as MessagesStatus;
  }

  private put(request: Request) {
    const { config_data, update_topics } = request.postDataJSON() as Put;
    this.puts.push({ config_data, update_topics });
    const undo = undoOf(this.file, config_data);
    const { cameras, ...file } = merge(this.file, config_data);
    this.file = {
      ...file,
      // a camera without anything of its own is still there
      cameras: {
        ...Object.fromEntries(
          Object.keys(this.file.cameras).map((name) => [name, {}]),
        ),
        ...(cameras as Saved["cameras"] | undefined),
      },
    };
    return { success: true, undo };
  }

  async install(page: Page) {
    const json = (path: string | RegExp, make: (request: Request) => unknown) =>
      page.route(path, (route) =>
        route.fulfill({ json: make(route.request()) }),
      );

    await json("**/api/config", () => this.config());
    await json("**/api/config/set", (request) => this.put(request));
    await json("**/api/builder/settings", () => this.settings());
    await json("**/api/builder/last_day", () =>
      Object.fromEntries(
        Object.keys(this.file.cameras).map((name) => [
          name,
          name === "front_door"
            ? {
                objects: { person: this.walks.length },
                movement: this.movement,
              }
            : { objects: {}, movement: {} },
        ]),
      ),
    );
    await json("**/api/builder/record_trial/*", (request) => {
      const camera = request.url().split("/").at(-1)!;
      (request.method() === "DELETE" ? this.ended : this.trials).push(camera);
      return { success: true };
    });
    await json("**/api/*/recordings?*", (request) => [
      {
        id: "1",
        start_time: Number(new URL(request.url()).searchParams.get("after")),
        duration: 10,
        segment_size: this.fileSize,
      },
    ]);
    await json("**/api/recordings/storage", () => ({}));
    await json("**/api/messages", () => this.status());
    await json("**/api/messages/test", (request) => {
      const body = request.postDataJSON() as {
        channel: string;
        camera: string;
      };
      this.tests.push(body);
      return this.answer(body.channel);
    });
    await json("**/api/sounds", () => ({
      ...{ enabled: true, available: true, waiting: 0 },
      ...{ active: [], lent: 0, microphones: this.microphones },
    }));
    await json("**/api/ffprobe**", () =>
      this.sound.map((hasSound) => ({
        return_code: 0,
        stdout: {
          streams: [
            { codec_type: "video" },
            ...(hasSound ? [{ codec_type: "audio" }] : []),
          ],
        },
      })),
    );
    await json("**/api/*/objects?*", () => {
      const now = Date.now() / 1000;
      return this.walks.map(([from, to], i) => ({
        id: `walk-${i}`,
        label: "person",
        sub_label: null,
        start_time: now - 3600 * (i + 1),
        end_time: now - 3600 * (i + 1) + 10,
        path: [
          [from, now - 3600 * (i + 1)],
          [to, now - 3600 * (i + 1) + 10],
        ],
      }));
    });
    await page.route("**/api/*/latest.webp**", (route) =>
      route.fulfill({ contentType: "image/webp", body: PLACEHOLDER_PNG }),
    );
    await json("**/api/stats", () =>
      statsFactory({
        service: {
          storage: { "/media/frigate/recordings": { free: this.free } },
        },
      }),
    );
  }
}

/** Finds whatever self.labels is at the moment, in the middle of the picture. */
const worker = (labels: string[]) => `
  self.onmessage = ({ data }) => {
    if (data.type === "load") {
      const { width, height } = data.model;
      const device = { kind: "gpu", vendor: "apple", half: true, size: { width, height } };
      self.postMessage({ type: "loaded", device });
    } else {
      const detections = ${JSON.stringify(labels)}.map((label) => (
        { label, score: 0.9, box: [0.4, 0.4, 0.6, 0.6] }
      ));
      self.postMessage({ type: "detected", id: data.id, detections, runTime: 8 });
    }
  };
`;

/** The page, the way somebody sees it. */
export class BuilderPage {
  constructor(
    readonly page: Page,
    readonly server: FakeBuilder,
  ) {}

  block(name: string) {
    return this.page
      .getByRole("group", { name: "Blocks" })
      .getByRole("button", { name: new RegExp(`^${name}`) });
  }

  picture(name = "Front Door") {
    return this.page.getByRole("group", { name: `Picture of ${name}` });
  }

  /** @param id Like "record" or "zone:" */
  card(id: string) {
    return this.page.locator(`[data-card^="${id}"]`).last();
  }

  get undo() {
    return this.page
      .locator("button:not([data-button])")
      .filter({ hasText: /^Undo$/ });
  }

  /** @param at Where to let go, as shares of what's below */
  async drag(name: string, onto: Locator, at: [number, number] = [0.5, 0.5]) {
    const block = this.block(name);
    await block.scrollIntoViewIfNeeded();
    await onto.scrollIntoViewIfNeeded();
    const from = (await block.boundingBox())!;
    const to = (await onto.boundingBox())!;
    const { mouse } = this.page;
    await mouse.move(from.x + 20, from.y + from.height / 2);
    await mouse.down();
    await mouse.move(to.x + to.width * at[0], to.y + to.height * at[1], {
      steps: 8,
    });
  }

  async drop(name: string, onto: Locator, at?: [number, number]) {
    await this.drag(name, onto, at);
    await this.page.mouse.up();
  }

  /** Wait until a card says something, like "Working". */
  async expectState(id: string, state: string) {
    await expect(this.card(id).getByRole("button").first()).toContainText(
      state,
      { timeout: 15_000 },
    );
  }
}

export async function openBuilder(
  app: FrigateApp,
  server = new FakeBuilder(),
): Promise<BuilderPage> {
  await openPage(app, "/settings?page=builder", {
    worker: worker(server.found),
    mock: async (page) => {
      await keepModel(page);
      await server.install(page);
    },
  });
  const builder = new BuilderPage(app.page, server);
  await expect(builder.picture()).toBeVisible({ timeout: 15_000 });
  return builder;
}
