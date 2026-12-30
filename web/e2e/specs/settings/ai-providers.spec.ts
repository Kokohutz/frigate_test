/** Who describes, chats, searches and listens, and one who sees for another. */
import { expect, test } from "../../fixtures/frigate-test";
import { FakeProviders, providerOf } from "../../helpers/ai-providers";
import {
  examsFor,
  findChoices,
  findCurrent,
  planFor,
} from "../../../src/lib/ai-providers/plan";

const claude = () =>
  providerOf("claude", [true, true, false, false], {
    provider: "anthropic",
    roles: ["descriptions", "chat"],
  });
const writer = () => providerOf("writer", [false, null, false, false]);
const eyes = () =>
  providerOf("eyes", [true, null, false, false], {
    provider: "ollama",
    place: "home",
  });

test.describe("Who can do which job @medium", () => {
  const ids = (ways: { id: string }[]) => ways.map(({ id }) => id);

  test("whoever can't see gets help from those who can", () => {
    const all = [claude(), writer(), eyes()];
    const { alone, helped, unable } = findChoices("descriptions", all);
    expect(ids(alone)).toEqual(["claude", "eyes"]);
    // Claude can see, but that way its pictures stay at home
    expect(ids(helped)).toEqual([
      "claude+eyes",
      "writer+claude",
      "writer+eyes",
    ]);
    expect(unable).toEqual([]);
    expect(findChoices("descriptions", [writer()]).unable).toEqual([
      { provider: "writer", model: "writer-model", lacks: "see" },
    ]);
  });

  test("helpers don't get help themselves", () => {
    const all = [{ ...claude(), pictures_by: "eyes" }, writer(), eyes()];
    // Claude doesn't look itself, so it can't look for others
    expect(ids(findChoices("descriptions", all).helped)).toEqual([
      "claude+eyes",
      "writer+eyes",
    ]);
  });

  test("a second job doesn't take the help away from the first", () => {
    const helped = {
      ...writer(),
      roles: ["descriptions" as const],
      pictures_by: "eyes",
    };
    const choices = findChoices("chat", [helped, eyes()]);
    expect(ids(choices.alone)).toEqual(["eyes"]);
    expect(ids(choices.helped)).toEqual(["writer+eyes"]);
    // it's free again for the job that needed the help
    const seeing = {
      ...claude(),
      pictures_by: "eyes",
      roles: ["chat" as const],
    };
    expect(ids(findChoices("descriptions", [seeing, eyes()]).alone)).toEqual([
      "claude",
      "eyes",
    ]);
  });

  test("searching needs somebody who compares, and somebody who sees", () => {
    const texts = providerOf("texts", [false, false, true, false]);
    const both = providerOf("both", [true, false, true, false]);
    const { alone, helped, unable } = findChoices("embeddings", [
      texts,
      both,
      eyes(),
    ]);
    expect(ids(alone)).toEqual(["both"]);
    // models for the search can't describe anything
    expect(ids(helped)).toEqual(["texts+eyes", "both+eyes"]);
    expect(unable.map(({ provider }) => provider)).toEqual(["eyes"]);
    // and who only compares texts can't write any
    expect(findChoices("descriptions", [texts, eyes()]).unable).toEqual([
      { provider: "texts", model: "texts-model", lacks: "write" },
    ]);
  });

  test("nobody can hear for another one", () => {
    const all = [claude(), providerOf("ears", [false, false, false, true])];
    const { alone, helped, unable } = findChoices("transcribe", all);
    expect(ids(alone)).toEqual(["ears"]);
    expect(helped).toEqual([]);
    expect(unable[0].lacks).toBe("hear");
  });

  test("who isn't allowed to is left out", () => {
    const all = [{ ...claude(), is_blocked: true }];
    expect(findChoices("chat", all)).toEqual({
      alone: [],
      helped: [],
      newModels: [],
      unable: [],
    });
  });

  test("a job moves with everything that belongs to it", () => {
    const all = [claude(), writer(), eyes()];
    const settings = { semantic_search: { model: "claude" } };
    const way = findChoices("chat", all).helped.find(
      ({ id }) => id === "writer+eyes",
    )!;
    expect(planFor("chat", way, all, settings)).toEqual({
      change: {
        genai: {
          claude: { roles: ["descriptions"] },
          writer: { roles: ["chat"], pictures_by: "eyes" },
        },
      },
      name: "writer",
      needsRestart: false,
      needsNewIndex: false,
    });
    expect(planFor("embeddings", "server", all, settings)).toMatchObject({
      change: { genai: {}, semantic_search: { model: "jinav1" } },
      needsRestart: true,
      name: null,
    });
  });

  test("Frigate does it itself as long as no provider is chosen", () => {
    const all = [{ ...claude(), roles: ["embeddings" as const] }];
    const search = (model: string) => ({ semantic_search: { model } });
    expect(findCurrent("embeddings", all, search("jinav1"))).toBe("server");
    expect(findCurrent("embeddings", all, search("claude"))).toMatchObject({
      provider: "claude",
    });
    expect(findCurrent("chat", all, {})).toBeNull();
  });

  test("everybody has to prove what the job needs", () => {
    const abilities = (...args: Parameters<typeof examsFor>) =>
      examsFor(...args).map(({ ability }) => ability);
    expect(abilities("descriptions", "a", null, null)).toEqual(["see"]);
    expect(abilities("chat", "a", null, false)).toEqual(["tools"]);
    expect(abilities("chat", "a", "b", true)).toEqual(["tools", "see"]);
    expect(abilities("transcribe", "a", null, true)).toEqual(["hear"]);
  });
});

test.describe("The page of AI providers @medium @mobile", () => {
  test("shows the way of a picture, and tests it after a change", async ({
    frigateApp,
  }) => {
    const server = new FakeProviders([claude(), writer(), eyes()]);
    const { page, job, choose } = await server.open(frigateApp);
    const row = job("descriptions");
    await expect(row.getByRole("list")).toHaveText(
      /^Pictures.*claude writes.*Description$/,
    );

    await choose("descriptions", /^writer, eyes looks at pictures/);
    await expect(row.getByRole("list")).toHaveText(
      /^Pictures.*eyes describes it.*writer writes.*Description$/,
    );
    await expect(row.getByText("Looks at a picture")).toBeVisible();
    await expect(row.getByText("Sees pictures. It took 1.3 s.")).toBeVisible();
    expect(server.trials).toEqual([
      { name: "writer", ability: "see", pictures_by: "eyes" },
    ]);
    expect(server.saved[0]).toMatchObject({
      requires_restart: 0,
      update_topic: "config/genai",
      config_data: {
        genai: {
          claude: { roles: ["chat"] },
          writer: { roles: ["descriptions"], pictures_by: "eyes" },
        },
      },
    });

    await page.getByRole("button", { name: "Undo" }).click();
    await expect(row.getByRole("list")).toHaveText(
      /^Pictures.*claude writes.*Description$/,
    );
  });

  test("tells why something doesn't work", async ({ frigateApp }) => {
    const server = new FakeProviders([claude()]);
    server.answer = () => ({
      works: false,
      said: "",
      detail: "Error 401: wrong key",
      seconds: 0.2,
    });
    const { job } = await server.open(frigateApp);
    await job("descriptions").getByRole("button", { name: "Test" }).click();
    await expect(job("descriptions")).toContainText(
      "Couldn't tell what's in a picture.",
    );
    await expect(job("descriptions")).toContainText("Error 401: wrong key");
  });

  test("offers other models of an account", async ({ frigateApp }) => {
    const account = providerOf("open", [true, true, false, false], {
      other_models: { hear: ["whisper-1"] },
    });
    const server = new FakeProviders([account]);
    const { page, job, choose } = await server.open(frigateApp);
    await expect(job("transcribe")).toContainText("Frigate, on this server");
    await choose("transcribe", /^whisper-1/);
    await expect(job("transcribe").getByRole("combobox")).toHaveText(
      "open-transcribe",
    );
    expect(server.saved[0]).toMatchObject({
      requires_restart: 1,
      config_data: {
        genai: {
          "open-transcribe": {
            copy_of: "open",
            model: "whisper-1",
            roles: ["transcribe"],
          },
        },
        audio_transcription: { model: "open-transcribe" },
      },
    });
    await expect(
      page.getByRole("button", { name: "Restart Frigate" }),
    ).toBeVisible();
  });

  test("names who could do what nobody here can", async ({ frigateApp }) => {
    const { page, job } = await new FakeProviders([claude()]).open(frigateApp);
    await expect(job("transcribe")).toContainText(
      "With a model made for it, these can: OpenAI, Google Gemini.",
    );
    await expect(job("transcribe")).toContainText("Turn it on");
    await job("transcribe").getByRole("combobox").click();
    await expect(
      page.getByRole("option", { name: /claude.*Can't hear/ }),
    ).toBeDisabled();
  });

  test("shows and tests what each one can do", async ({ frigateApp }) => {
    const server = new FakeProviders([claude(), eyes()]);
    const { page } = await server.open(frigateApp);
    const row = page.locator('[data-provider="eyes"]');
    await expect(row.locator('[data-ability="see"]')).toHaveAttribute(
      "data-can",
      "yes",
    );
    await expect(row.locator('[data-ability="tools"]')).toHaveAttribute(
      "data-can",
      "maybe",
    );
    await page.getByRole("button", { name: "Test eyes" }).click();
    await expect(row.getByText("Can look things up.")).toBeVisible();
    // it's certain that the others don't work
    expect(server.trials.map(({ ability }) => ability)).toEqual([
      "see",
      "tools",
    ]);
  });

  test("a refused change says why, and nothing is tested", async ({
    frigateApp,
  }) => {
    const server = new FakeProviders([claude(), eyes()]);
    server.refusal = "The file is read-only.";
    const { page, job, choose } = await server.open(frigateApp);
    await choose("chat", /^eyes/);
    await expect(page.getByText("The file is read-only.")).toBeVisible();
    await expect(job("chat").getByRole("combobox")).toHaveText("claude");
    expect(server.trials).toEqual([]);
  });

  test("works without providers, and without a server", async ({
    frigateApp,
  }) => {
    const server = new FakeProviders([]);
    const { page } = await server.open(frigateApp);
    await expect(page.getByText("There's no provider yet.")).toBeVisible();
    server.hasFailed = true;
    await server.open(frigateApp);
    await expect(page.getByText("The server doesn't answer.")).toBeVisible({
      timeout: 20_000,
    });
    server.hasFailed = false;
    await page.getByRole("button", { name: "Try again" }).click();
    await expect(page.getByText("There's no provider yet.")).toBeVisible();
  });
});
