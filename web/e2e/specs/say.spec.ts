/**
 * Typed sentences: how they're spoken, and a camera that says them, in a voice that the
 * device makes. Talking by microphone always goes first.
 */
import type { Page } from "@playwright/test";
import { expect, type FrigateApp, test } from "../fixtures/frigate-test";
import { viewerProfile } from "../fixtures/mock-data/profile";
import { openCamera } from "../helpers/remote";
import { Sounds, readWords } from "../../src/lib/voice/sounds";
import { type Said, speak, STYLE } from "../../src/lib/voice/speak";
import { toSpoken } from "../../src/lib/voice/spoken";

test.describe("Writing out what's said @medium", () => {
  for (const [text, spoken] of [
    ["I'll be back at 3:45pm.", "I'll be back at three forty five PM."],
    ["It's 12:00 now", "It's twelve o'clock now"],
    ["At 14:30 or 07:05", "At fourteen thirty or seven oh five"],
    ["On 2026-10-13.", "On October thirteenth, twenty twenty six."],
    [
      "It costs $5.99 or €1",
      "It costs five dollars and ninety nine cents or one euro",
    ],
    ["Call 555-0123", "Call five five five, zero one two three"],
    [
      "Dr. Smith, apt. 4B, 3rd floor",
      "doctor Smith, apartment four B, third floor",
    ],
    ["Wait 5min... 10-15 minutes", "Wait five minutes. ten to fifteen minutes"],
    ["It's -3°C", "It's minus three degrees Celsius"],
    [
      "1,234 & 007",
      "one thousand two hundred and thirty four and zero zero seven",
    ],
    [
      "Closed since 1905 (really): go!",
      "Closed since nineteen oh five, really, go!",
    ],
    ["See https://example.com/a?b=1 now", "See the link now"],
  ]) {
    test(text, () => expect(toSpoken(text)).toBe(spoken));
  }

  const words = readWords(
    [
      "a ɐ",
      "A ˈA",
      "apple ˈæpᵊl",
      "door dˈɔɹ",
      "D dˈi",
      "H ˈAʧ",
      "L ˈɛl",
      "leave lˈiv",
      "P pˈi",
      "S ˈɛs",
      "the ðə",
      "to tu",
      "U jˈu",
      "ups ˈʌps",
    ].join("\n"),
  );
  const guessed: string[] = [];
  const sounds = new Sounds(words, async (word) => {
    guessed.push(word);
    return "gˈɛs";
  });

  for (const [what, text, said] of [
    [
      "the little words before a vowel",
      "the door, the apple",
      ["ðə dˈɔɹ, ði ˈæpᵊl"],
    ],
    ["letters of a short form", "UPS to DHL", ["jˈupˈiˈɛs tə dˈiˈAʧˈɛl"]],
    ["words in capitals as words", "LEAVE THE DOOR!", ["lˈiv ðə dˈɔɹ!"]],
    ["nothing if there's nothing to say", "?! 👋 …", []],
    ["nothing of another script", "Привет", []],
  ] as [string, string, string[]][]) {
    test(`says ${what}`, async () =>
      expect(await sounds.of(text)).toEqual(said));
  }

  test("guesses names, without what's above their letters", async () => {
    guessed.length = 0;
    expect(await sounds.of("Zoë's door")).toEqual([
      "gˈɛss dˈɔɹ".replace("ss", "sᵻz"),
    ]);
    expect(guessed).toEqual(["Zoe"]);
  });

  test("splits long texts, rather between sentences", async () => {
    const parts = await sounds.of("Leave the door. ".repeat(40));
    expect(parts.length).toBeGreaterThan(1);

    for (const part of parts) {
      expect(part.length).toBeLessThanOrEqual(360);
      expect(part).toMatch(/^lˈiv.*\.$/);
    }
  });

  test("tries again if the model makes something unusable", async () => {
    const answers = [NaN, NaN, 0.05];
    const say = async (): Promise<Said> => ({
      samples: new Float32Array(4000).fill(answers.shift()!),
      lengths: [2, 4, 4],
    });
    const model = { signs: { d: 1, ɔ: 2, ɹ: 3 }, rate: 24000 };
    const samples = await speak(
      say,
      sounds,
      model,
      new Float32Array(510 * STYLE),
      "door",
    );
    expect(answers).toEqual([]);
    // without the end, where the model says nothing, and as loud as all others
    expect(samples).toHaveLength(2800);
    expect(samples![1000]).toBeGreaterThan(0.15);
    expect(
      await speak(say, sounds, model, new Float32Array(510 * STYLE), "!"),
    ).toBeNull();
  });
});

/** Says everything in half a second, and nothing of another script. */
const VOICE = `
  const said = new BroadcastChannel("said");
  self.onmessage = async ({ data: { number, request } }) => {
    said.postMessage([request.voice, request.text]);
    if (request.text === "Break") {
      self.postMessage({ number, error: "No memory" });
      return;
    }
    const samples = /[a-z]/i.test(request.text)
      ? new Float32Array(request.text.length > 60 ? 240000 : 12000).fill(0.1)
      : null;
    self.postMessage({ number, response: { samples } });
  };
`;

async function openSpeaker(
  app: FrigateApp,
  home: Parameters<typeof openCamera>[1] = {},
) {
  const { page } = app;
  await page.route("**/assets/voice.worker*.js", (route) =>
    route.fulfill({ contentType: "text/javascript", body: VOICE }),
  );
  await page.route("**/api/speaking/model", (route) =>
    route.fulfill({ json: { id: "abc", rate: 24000, voices: [] } }),
  );
  await page.addInitScript(() => {
    const said: string[][] = [];
    Object.assign(window, { __said: said });
    new BroadcastChannel("said").onmessage = ({ data }) => said.push(data);
  });
  const camera = await openCamera(app, { talks: true, ...home });
  const button = page.getByRole("button", {
    name: "Type what the camera says",
  });
  await expect(button).toBeEnabled();
  const panel = page.getByTestId("say-panel");
  return {
    ...camera,
    button,
    panel,
    open: async () => {
      await button.click();
      await expect(panel).toBeVisible();
    },
    text: panel.getByRole("textbox", { name: "What should the camera say?" }),
    say: panel.getByRole("button", { name: "Say it" }),
    status: panel.getByRole("status"),
    press: (name: string) =>
      panel.getByRole("button", { name, exact: true }).click(),
    said: () =>
      page.evaluate(() => (window as unknown as { __said: string[][] }).__said),
  };
}

const LONG =
  "This is a sentence that's long enough to do something while it's said.";
const READY = "I'll be there in a moment.";

const isOver = (page: Page) =>
  expect(
    page.getByRole("button", { name: "Type what the camera says" }),
  ).toBeVisible();

test.describe("Saying a typed sentence @medium", () => {
  test("goes to the camera, which is free again afterwards", async ({
    frigateApp,
  }) => {
    const { open, text, say, status, speaker, said } =
      await openSpeaker(frigateApp);
    await open();
    await expect(say).toBeDisabled();
    await text.fill("  The gate is open. ");
    await text.press("Enter");
    await expect(status).toHaveText("The camera says it.");
    expect(await speaker()).toBe("voice");
    await expect(status).toHaveText("The voice speaks English.");
    expect(await speaker()).toBe("nothing");
    expect(await said()).toEqual([["iris", "The gate is open."]]);
    // it can be changed a little and said again
    await expect(text).toHaveValue("  The gate is open. ");
  });

  test("says a ready-made sentence with one click, and stops", async ({
    frigateApp,
  }) => {
    const { open, press, status, speaker, text, said } =
      await openSpeaker(frigateApp);
    await open();
    await press(READY);
    await expect(status).toHaveText("The camera says it.");
    await text.fill(LONG);
    await expect(status).toHaveText("The voice speaks English.");
    await text.press("Enter");
    await expect(status).toHaveText("The camera says it.");
    await press("Stop");
    await expect(status).toHaveText("The voice speaks English.");
    await expect.poll(speaker).toBe("nothing");
    expect(await said()).toEqual([
      ["iris", READY],
      ["iris", LONG],
    ]);
  });

  test("lets somebody listen first, without the camera", async ({
    frigateApp,
  }) => {
    const { open, text, press, status, speaker } =
      await openSpeaker(frigateApp);
    await open();
    await text.fill("Hello");
    await press("Listen here first");
    await expect(status).toHaveText("Only you hear this.");
    expect(await speaker()).toBe("nothing");
    await expect(status).toHaveText("The voice speaks English.");
  });

  test("stops at once for whoever wants to talk", async ({ frigateApp }) => {
    test.skip(frigateApp.isMobile, "the sheet covers the button");
    const { page } = frigateApp;
    const { open, text, status, talk, speaker } = await openSpeaker(frigateApp);
    await open();
    await text.fill(LONG);
    await text.press("Enter");
    await expect(status).toHaveText("The camera says it.");
    await page.keyboard.press("Escape");
    await expect(
      page.getByRole("button", { name: "The camera says something" }),
    ).toBeVisible();
    await talk.hover();
    const pressed = Date.now();
    await page.mouse.down();
    await expect(talk).toHaveText("Speak now");
    await expect.poll(speaker).toBe("voice");
    await isOver(page);
    expect(await page.evaluate(() => window.__microphones.length)).toBe(1);
    // less would be a tap, which goes on
    await expect.poll(() => Date.now() - pressed).toBeGreaterThan(400);
    await page.mouse.up();
    await expect(talk).toHaveText("Hold to talk");
    expect(await speaker()).toBe("silence");

    // and the camera is free for a sentence right after that
    await open();
    await text.fill(LONG);
    await text.press("Enter");
    await expect(status).toHaveText("The camera says it.");
    expect(await speaker()).toBe("voice");
    expect(await page.evaluate(() => window.__microphones.length)).toBe(1);
  });

  test("leaves the keys to whoever types", async ({ frigateApp }) => {
    test.skip(frigateApp.isMobile, "no keys");
    const { page } = frigateApp;
    const { open, text, talk, moves, speaker } = await openSpeaker(frigateApp, {
      moves: true,
    });
    await open();
    await text.pressSequentially("that 1 mat+");
    await text.press("ArrowLeft");
    await expect(text).toHaveValue("that 1 mat+");
    await expect(talk).toHaveText("Hold to talk");
    expect(await speaker()).toBe("nothing");
    expect((await moves()).filter((move) => move !== "STOP")).toEqual([]);
    await page.keyboard.press("Escape");
    await expect(text).toBeHidden();
    expect(page.url()).toContain("front_door");
  });

  test("says what's wrong", async ({ frigateApp }) => {
    const { page } = frigateApp;
    const { open, text, status, speaker } = await openSpeaker(frigateApp);
    await open();

    for (const [sentence, message] of [
      ["Привет", "The voice can't say that."],
      ["Break", "This device couldn't make the voice."],
    ]) {
      await text.fill(sentence);
      await text.press("Enter");
      await expect(page.getByText(message)).toBeVisible();
      await expect(status).toHaveText("The voice speaks English.");
      await expect.poll(speaker).toBe("nothing");
    }
  });

  test("lets admins change the sentences and the voice", async ({
    frigateApp,
  }) => {
    const { page } = frigateApp;
    const { open, panel, text, press, said } = await openSpeaker(frigateApp);
    const changes: Record<string, unknown>[] = [];
    await page.route("**/api/config/set", (route) => {
      changes.push(route.request().postDataJSON().config_data.speaking);
      return route.fulfill({ json: { success: true } });
    });
    await open();
    await press("Edit");
    const keep = panel.getByRole("button", { name: "Add what I typed above" });
    await expect(keep).toBeDisabled();
    await text.fill("Come in!");
    await keep.click();
    await expect(text).toHaveValue("");
    await press(`Remove “${READY}”`);
    await expect.poll(() => changes.length).toBe(2);
    const [added, removed] = changes as { sentences: string[] }[];
    expect(added.sentences[0]).toBe("Come in!");
    expect(added.sentences).toContain(READY);
    expect(removed.sentences).not.toContain(READY);
    expect(removed.sentences.length).toBeGreaterThan(2);

    await panel.getByRole("radio", { name: "Otis" }).click();
    await expect.poll(() => changes.at(-1)).toEqual({ voice: "otis" });
    // it says something, so that they know what it's like
    await expect.poll(async () => (await said()).at(-1)?.[0]).toBe("otis");
    await press("Done");
    await expect(panel.getByRole("button", { name: READY })).toBeVisible();
  });

  test("is there for everybody, but only admins change it", async ({
    frigateApp,
  }) => {
    const { open, panel } = await openSpeaker(frigateApp, {
      profile: viewerProfile(),
    });
    await open();
    await expect(panel.getByRole("button", { name: READY })).toBeVisible();
    await expect(panel.getByRole("button", { name: "Edit" })).toHaveCount(0);
  });

  test("also opens while the video fills the screen", async ({
    frigateApp,
  }) => {
    test.skip(frigateApp.isMobile, "phones show the buttons below the video");
    const { page } = frigateApp;
    const { open, panel } = await openSpeaker(frigateApp, { moves: true });
    await page.getByRole("button", { name: /full ?screen/i }).click();
    await expect
      .poll(() => page.evaluate(() => !!document.fullscreenElement))
      .toBe(true);
    await open();
    const isInside = (selector: string) =>
      page.evaluate(
        (selector) => !!document.fullscreenElement?.querySelector(selector),
        selector,
      );
    await expect(panel).toBeInViewport();
    expect(await isInside("[data-testid=say-panel]")).toBe(true);
    await page.keyboard.press("Escape");
    await expect(panel).toBeHidden();
    await page.getByRole("button", { name: "PTZ camera presets" }).click();
    await expect(page.getByRole("menuitem", { name: "Garden" })).toBeVisible();
    expect(await isInside("[role=menu]")).toBe(true);
  });

  test("fits on every screen @mobile", async ({ frigateApp }) => {
    const { page } = frigateApp;
    const { open, panel, press, text } = await openSpeaker(frigateApp);
    await open();
    await press("Edit");
    await text.fill("Donaudampfschifffahrtsgesellschaft".repeat(8));
    expect(
      await panel.evaluate(({ parentElement: sheet }) =>
        sheet ? sheet.scrollWidth - sheet.clientWidth : null,
      ),
    ).toBeLessThanOrEqual(0);
    expect(
      await page.evaluate(
        () => document.documentElement.scrollWidth - window.innerWidth,
      ),
    ).toBeLessThanOrEqual(0);
  });
});
