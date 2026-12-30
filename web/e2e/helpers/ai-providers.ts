/** Plays the server for the page that says which AI provider does what. */
import { readFileSync } from "node:fs";
import type { Page } from "@playwright/test";
import type { FrigateApp } from "../fixtures/frigate-test";
import { configFactory } from "../fixtures/mock-data/config";
import type {
  Ability,
  AiProvider,
  Trial,
  TrialResult,
} from "../../src/types/aiProviders";

const CONFIG_SCHEMA = JSON.parse(
  readFileSync("e2e/fixtures/mock-data/config-schema.json", "utf-8"),
);

type Can = boolean | null;

/** @param can Whether it can see, use tools, embed and hear */
export function providerOf(
  name: string,
  can: [Can, Can, Can, Can],
  changes: Partial<AiProvider> = {},
): AiProvider {
  const abilities = Object.fromEntries(
    (["see", "tools", "embed", "hear"] as Ability[]).map((ability, index) => [
      ability,
      { can: can[index], source: can[index] === null ? "unknown" : "name" },
    ]),
  ) as AiProvider["abilities"];

  return {
    name,
    provider: "openai",
    model: `${name}-model`,
    roles: [],
    pictures_by: null,
    is_blocked: false,
    place: "internet",
    other_models: {},
    abilities,
    ...changes,
  };
}

const OFFERS = {
  openai: ["see", "tools", "embed", "hear"],
  gemini: ["see", "tools", "embed", "hear"],
  ollama: ["see", "tools", "embed"],
  anthropic: ["see", "tools"],
};

type Entry = {
  roles?: AiProvider["roles"];
  pictures_by?: string | null;
  copy_of?: string;
  model?: string;
};

type ConfigData = {
  genai: Record<string, Entry>;
  semantic_search?: { model: string };
  audio_transcription?: { model: string };
};

export class FakeProviders {
  settings = {
    semantic_search: { enabled: false, model: "jinav1" },
    audio_transcription: { enabled: false, model: "whisper" },
  };
  saved: { requires_restart: number; config_data: ConfigData }[] = [];
  trials: Trial[] = [];
  refusal: string | null = null;
  hasFailed = false;
  answer: (trial: Trial) => TrialResult = () => ({
    works: true,
    said: "4711",
    detail: "",
    seconds: 1.25,
  });

  constructor(public providers: AiProvider[]) {}

  private config() {
    return configFactory({
      ...this.settings,
      genai: Object.fromEntries(
        this.providers.map(({ name, provider, model, roles }) => [
          name,
          { provider, model, roles },
        ]),
      ),
    });
  }

  private save(config_data: ConfigData) {
    const undo: ConfigData = { genai: {} };

    for (const [name, entry] of Object.entries(config_data.genai)) {
      const changes = { ...entry };
      delete changes.copy_of;
      let provider = this.providers.find((one) => one.name === name);

      if (!provider) {
        provider = providerOf(name, [false, false, false, true]);
        this.providers.push(provider);
      }

      undo.genai[name] = {
        roles: provider.roles,
        pictures_by: provider.pictures_by,
      };
      Object.assign(provider, changes);
    }

    for (const key of ["semantic_search", "audio_transcription"] as const) {
      const section = config_data[key];

      if (section) {
        undo[key] = { model: this.settings[key].model };
        Object.assign(this.settings[key], section);
      }
    }

    return undo;
  }

  async install(page: Page) {
    await page.route("**/api/config/schema.json", (route) =>
      route.fulfill({ json: CONFIG_SCHEMA }),
    );
    await page.route("**/api/config", (route) =>
      route.fulfill({ json: this.config() }),
    );
    await page.route("**/api/config/set", (route) => {
      const body = route.request().postDataJSON();
      this.saved.push(body);
      return this.refusal
        ? route.fulfill({
            status: 400,
            json: { success: false, message: this.refusal },
          })
        : route.fulfill({
            json: { success: true, undo: this.save(body.config_data) },
          });
    });
    await page.route("**/api/genai/abilities", (route) =>
      this.hasFailed
        ? route.fulfill({ status: 500, json: {} })
        : route.fulfill({
            json: { providers: this.providers, offers: OFFERS },
          }),
    );
    await page.route("**/api/genai/trial", async (route) => {
      const trial = route.request().postDataJSON() as Trial;
      this.trials.push(trial);
      await new Promise((resolve) => setTimeout(resolve, 150));
      return route.fulfill({ json: this.answer(trial) });
    });
    await page.route("**/api/genai/models", (route) =>
      route.fulfill({ json: {} }),
    );
  }

  async open(app: FrigateApp) {
    const { page } = app;
    await this.install(page);
    await app.goto("/settings?page=integrationGenerativeAi");
    const job = (name: AiProvider["roles"][number]) =>
      page.locator(`[data-job="${name}"]`);

    return {
      page,
      job,
      choose: async (name: AiProvider["roles"][number], option: RegExp) => {
        await job(name).getByRole("combobox").click();
        await page.getByRole("option", { name: option }).click();
      },
    };
  }
}
