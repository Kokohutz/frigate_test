/**
 * Generative AI provider settings tests -- MEDIUM tier.
 *
 * A model name belongs to its provider, so switching provider clears the model
 * field. The roles widget strips a role only for a model or provider picked in
 * the form, never when capability data arrives for the saved entry, which would
 * dirty the section on load and silently drop the role on the next save.
 */

import { readFileSync } from "node:fs";
import { resolve, dirname } from "node:path";
import { fileURLToPath } from "node:url";
import { test, expect } from "../../fixtures/frigate-test";
import type { Page } from "@playwright/test";
import { configFactory } from "../../fixtures/mock-data/config";

const __dirname = dirname(fileURLToPath(import.meta.url));
const CONFIG_SCHEMA = JSON.parse(
  readFileSync(
    resolve(__dirname, "../../fixtures/mock-data/config-schema.json"),
    "utf-8",
  ),
);

const ENTRY = "audio";
const SETTINGS_URL = "/settings?page=integrationGenerativeAi";
const UNSAVED = "You have unsaved changes";
const MODEL_PLACEHOLDER = "Select or enter a model…";

type Entry = {
  provider: string;
  model: string;
  base_url?: string;
  roles: string[];
  router?: Record<string, unknown>;
};

type ProviderInfo = {
  models: string[];
  supports_transcription: boolean;
  model_capabilities?: Record<string, { supports_transcription?: boolean }>;
};

async function installRoutes(page: Page, entry: Entry, info: ProviderInfo) {
  const config = configFactory({ genai: { [ENTRY]: entry } });

  await page.route("**/api/config/schema.json", (route) =>
    route.fulfill({ json: CONFIG_SCHEMA }),
  );
  await page.route("**/api/config", (route) => {
    if (route.request().method() === "GET") {
      return route.fulfill({ json: config });
    }
    return route.fulfill({ json: { success: true } });
  });
  await page.route("**/api/config/raw_paths", (route) =>
    route.fulfill({ json: { genai: { [ENTRY]: entry } } }),
  );
  await page.route("**/api/genai/abilities", (route) =>
    route.fulfill({ json: { providers: [], offers: {} } }),
  );
  await page.route("**/api/genai/models", (route) =>
    route.fulfill({
      json: {
        [ENTRY]: {
          roles: entry.roles,
          supports_toggleable_thinking: false,
          supports_embeddings: true,
          model_capabilities: {},
          ...info,
        },
      },
    }),
  );
}

function roleSwitch(page: Page, role: string) {
  return page.locator(`#root_${ENTRY}_roles-${role}`);
}

test.describe("genai provider settings @medium", () => {
  test("a saved role the provider cannot confirm stays and is not dirty", async ({
    frigateApp,
  }) => {
    // The server does not serve the saved model, so the backend reports every
    // capability as false for the entry.
    await installRoutes(
      frigateApp.page,
      {
        provider: "llamacpp",
        model: "stale-model",
        base_url: "http://llama:8080",
        roles: ["transcribe"],
      },
      { models: ["qwen3-asr"], supports_transcription: false },
    );
    await frigateApp.goto(SETTINGS_URL);

    await expect(roleSwitch(frigateApp.page, "transcribe")).toBeVisible();
    await expect(roleSwitch(frigateApp.page, "transcribe")).toBeChecked();

    // Give any stripping effect time to fire, then confirm the section stayed
    // clean.
    await frigateApp.page.waitForTimeout(1000);
    await expect(frigateApp.page.getByText(UNSAVED)).toBeHidden();
    await expect(roleSwitch(frigateApp.page, "transcribe")).toBeChecked();
  });

  test("only a router offers accounts, and only a router saves them", async ({
    frigateApp,
  }) => {
    await installRoutes(
      frigateApp.page,
      { provider: "openai", model: "gpt-4o", roles: ["descriptions"] },
      { models: ["gpt-4o"], supports_transcription: true },
    );
    const saved: unknown[] = [];
    await frigateApp.page.route("**/api/config/set", (route) => {
      saved.push(route.request().postDataJSON().config_data);
      return route.fulfill({ json: { success: true } });
    });
    await frigateApp.goto(SETTINGS_URL);

    const url = frigateApp.page.locator(`#root_${ENTRY}_base_url`);
    const router = frigateApp.page.getByText("Router", { exact: true });
    await expect(url).toBeVisible();
    await expect(router).toHaveCount(0);

    // a change to an ordinary provider saves that change and nothing else
    await url.fill("http://llama:8080");
    await frigateApp.page
      .getByRole("button", { name: "Save", exact: true })
      .click();
    await expect
      .poll(() => saved)
      .toEqual([{ genai: { [ENTRY]: { base_url: "http://llama:8080" } } }]);

    // a router brings its accounts and has no address or model of its own
    await frigateApp.page.locator(`#root_${ENTRY}_provider`).click();
    await frigateApp.page
      .getByRole("option", { name: "router", exact: true })
      .click();
    await expect(router).toBeVisible();
    await expect(
      frigateApp.page.locator('a[href$="/guides/account-pools"]'),
    ).toBeVisible();
    await expect(url).toHaveCount(0);
    await expect(frigateApp.page.locator(`#root_${ENTRY}_model`)).toHaveCount(
      0,
    );
  });

  test("a saved router shows its accounts and is not dirty", async ({
    frigateApp,
  }) => {
    await installRoutes(
      frigateApp.page,
      {
        provider: "router",
        model: "",
        roles: ["descriptions"],
        router: {
          strategy: "priority",
          cooldown_seconds: 60,
          max_attempts: 3,
          accounts: [
            { name: "home-pc", enabled: true, provider: "ollama", model: "m" },
          ],
        },
      },
      { models: [], supports_transcription: true },
    );
    await frigateApp.goto(SETTINGS_URL);

    await frigateApp.page.getByText("Router", { exact: true }).click();
    await expect(
      frigateApp.page.getByText("home-pc · ollama · m"),
    ).toBeVisible();
    await expect(frigateApp.page.getByText(UNSAVED)).toBeHidden();
  });

  test("switching provider clears the model", async ({ frigateApp }) => {
    await installRoutes(
      frigateApp.page,
      {
        provider: "openai",
        model: "gpt-4o",
        roles: ["descriptions"],
      },
      { models: ["gpt-4o"], supports_transcription: true },
    );
    await frigateApp.goto(SETTINGS_URL);

    const model = frigateApp.page.locator(`#root_${ENTRY}_model`);
    await expect(model).toHaveText("gpt-4o");

    await frigateApp.page.locator(`#root_${ENTRY}_provider`).click();
    await frigateApp.page.getByRole("option", { name: "llamacpp" }).click();

    await expect(model).toHaveText(MODEL_PLACEHOLDER);
    await expect(frigateApp.page.getByText(UNSAVED)).toBeVisible();
  });

  test("switching back to the saved provider drops the other provider's model", async ({
    frigateApp,
  }) => {
    await installRoutes(
      frigateApp.page,
      {
        provider: "openai",
        model: "gpt-4o",
        roles: ["descriptions"],
      },
      { models: ["gpt-4o", "qwen3"], supports_transcription: true },
    );
    await frigateApp.goto(SETTINGS_URL);

    const model = frigateApp.page.locator(`#root_${ENTRY}_model`);
    const provider = frigateApp.page.locator(`#root_${ENTRY}_provider`);
    await expect(model).toHaveText("gpt-4o");

    await provider.click();
    await frigateApp.page.getByRole("option", { name: "llamacpp" }).click();
    // once the first list has closed, which would close the next one as well
    await expect(provider).toBeFocused();
    await model.click();
    await frigateApp.page.getByRole("option", { name: "qwen3" }).click();
    await expect(model).toHaveText("qwen3");

    // the model picked for llamacpp must not carry over to openai, and the
    // saved one isn't filled back in since the endpoint may have changed
    await provider.click();
    await frigateApp.page
      .getByRole("option", { name: "openai", exact: true })
      .click();

    await expect(model).toHaveText(MODEL_PLACEHOLDER);
  });

  test("undo after switching provider brings back the saved model", async ({
    frigateApp,
  }) => {
    await installRoutes(
      frigateApp.page,
      {
        provider: "openai",
        model: "gpt-4o",
        roles: ["descriptions"],
      },
      { models: ["gpt-4o"], supports_transcription: true },
    );
    await frigateApp.goto(SETTINGS_URL);

    const model = frigateApp.page.locator(`#root_${ENTRY}_model`);
    await frigateApp.page.locator(`#root_${ENTRY}_provider`).click();
    await frigateApp.page.getByRole("option", { name: "llamacpp" }).click();
    await expect(model).toHaveText(MODEL_PLACEHOLDER);

    await frigateApp.page.getByRole("button", { name: "Undo" }).click();

    await expect(model).toHaveText("gpt-4o");
    await expect(frigateApp.page.getByText(UNSAVED)).toBeHidden();
  });

  test("picking a model that cannot transcribe strips the role", async ({
    frigateApp,
  }) => {
    await installRoutes(
      frigateApp.page,
      {
        provider: "llamacpp",
        model: "qwen3-asr",
        base_url: "http://llama:8080",
        roles: ["transcribe"],
      },
      {
        models: ["qwen3-asr", "text-only"],
        supports_transcription: true,
        model_capabilities: {
          "qwen3-asr": { supports_transcription: true },
          "text-only": { supports_transcription: false },
        },
      },
    );
    await frigateApp.goto(SETTINGS_URL);

    await expect(roleSwitch(frigateApp.page, "transcribe")).toBeChecked();

    await frigateApp.page.locator(`#root_${ENTRY}_model`).click();
    await frigateApp.page.getByRole("option", { name: "text-only" }).click();

    await expect(roleSwitch(frigateApp.page, "transcribe")).toBeHidden();
    await expect(frigateApp.page.getByText(UNSAVED)).toBeVisible();
  });

  test("Claude: chat API or Agent SDK, with download and test", async ({
    frigateApp,
  }) => {
    const { page } = frigateApp;
    await installRoutes(
      page,
      { provider: "anthropic", model: "some-model", roles: ["descriptions"] },
      { models: ["some-model"], supports_transcription: false },
    );

    // plays frigate/api/claude.py
    const sdk = {
      state: "missing",
      version: "1.2.3",
      size: 158_000_000,
      progress: null as number | null,
      problem: null as string | null,
    };
    await page.route("**/api/genai/agent_sdk", (route) => {
      if (route.request().method() === "POST") {
        Object.assign(sdk, { state: "installing", progress: 0.4 });
      }
      return route.fulfill({ json: sdk });
    });
    const asked: Record<string, unknown>[] = [];
    let answer: object = { success: true, answer: "A red circle.", seconds: 1 };
    await page.route("**/api/genai/try_claude", (route) => {
      asked.push(route.request().postDataJSON());
      return route.fulfill({ json: answer });
    });
    const saved: unknown[] = [];
    await page.route("**/api/config/set", (route) => {
      saved.push(route.request().postDataJSON().config_data);
      return route.fulfill({ json: { success: true } });
    });
    await frigateApp.goto(SETTINGS_URL);

    const agent = page.getByRole("radio", { name: "Claude Agent SDK" });
    const test = page.getByRole("button", { name: "Test with a picture" });
    await expect(page.getByRole("radio", { name: "Chat API" })).toBeChecked();
    await test.click();
    await expect(
      page.getByText("Claude saw “A red circle” and took 1 seconds"),
    ).toBeVisible();
    expect(asked.at(-1)).toMatchObject({
      anthropic_api: "chat",
      model: "some-model",
      name: ENTRY,
      account: null,
    });

    // the result was about the other one, and the SDK has to be there first
    await agent.click();
    await expect(page.getByText("Claude saw")).toHaveCount(0);
    await expect(test).toBeDisabled();
    await page.getByRole("button", { name: "Download the SDK (158" }).click();
    await expect(page.getByText("Downloading the SDK: 40%")).toBeVisible();
    Object.assign(sdk, { state: "failed", problem: "No internet" });
    await expect(page.getByText("No internet")).toBeVisible();
    await page.getByRole("button", { name: "Try again" }).click();
    await expect(page.getByText("Downloading the SDK: 40%")).toBeVisible();
    Object.assign(sdk, { state: "ready", problem: null });
    await expect(page.getByText("Version 1.2.3 of the SDK")).toBeVisible();

    answer = { success: false, message: "invalid x-api-key" };
    await test.click();
    await expect(page.getByText("invalid x-api-key")).toBeVisible();
    expect(asked.at(-1)).toMatchObject({ anthropic_api: "agent_sdk" });

    await page.getByRole("button", { name: "Save", exact: true }).click();
    await expect
      .poll(() => saved)
      .toEqual([{ genai: { [ENTRY]: { anthropic_api: "agent_sdk" } } }]);

    // others have no such choice
    await page.locator(`#root_${ENTRY}_provider`).click();
    await page.getByRole("option", { name: "openai", exact: true }).click();
    await expect(agent).toHaveCount(0);
  });

  test("an account of a pool can use the Agent SDK too", async ({
    frigateApp,
  }) => {
    const { page } = frigateApp;
    const account = {
      name: "mine",
      enabled: true,
      provider: "anthropic",
      anthropic_api: "agent_sdk",
      model: "some-model",
    };
    await installRoutes(
      page,
      {
        provider: "router",
        model: "",
        roles: ["descriptions"],
        router: {
          strategy: "priority",
          cooldown_seconds: 60,
          max_attempts: 3,
          accounts: [account],
        },
      },
      { models: [], supports_transcription: false },
    );
    await page.route("**/api/genai/agent_sdk", (route) =>
      route.fulfill({ json: { state: "ready", version: "1.2.3", size: 1e8 } }),
    );
    let asked: Record<string, unknown> = {};
    await page.route("**/api/genai/try_claude", (route) => {
      asked = route.request().postDataJSON();
      return route.fulfill({
        json: { success: true, answer: "A circle", seconds: 2 },
      });
    });
    await frigateApp.goto(SETTINGS_URL);
    await page.getByText("Router", { exact: true }).click();
    await page.getByText("mine · anthropic · some-model").click();
    await page.getByRole("button", { name: "Test with a picture" }).click();
    await expect(page.getByText("Claude saw “A circle”")).toBeVisible();
    expect(asked).toMatchObject({
      anthropic_api: "agent_sdk",
      name: ENTRY,
      account: "mine",
    });
  });
});
