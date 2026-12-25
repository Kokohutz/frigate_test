/**
 * What takes the server's CPU time, and how to save some of it: the Tune-Up tab of
 * the System page.
 */
import type { Page } from "@playwright/test";
import { test, expect, type FrigateApp } from "../fixtures/frigate-test";
import { statsFactory } from "../fixtures/mock-data/stats";
import { systemTab } from "../helpers/system-tabs";
import { installWsFrameCapture, waitForWsFrame } from "../helpers/ws-frames";
import type {
  CameraCosts,
  Saving,
  SavingDone,
  ServerLoad,
  TuneUp,
} from "../../src/types/tuneUp";
import {
  formatShare,
  getLargestParts,
  getResults,
  groupSavings,
} from "../../src/utils/tuneUp";

const TAB = "/system#tuneUp";

const SERVER: ServerLoad = {
  cores: 2,
  limit: 2,
  held_back: 0,
  total: 120,
  frigate: 60,
  short_pct: 0,
  parts: { go2rtc: 6, main: 5, output: 2, recording: 0.3, web: 0.02 },
};

const COSTS: CameraCosts = {
  video: 20,
  look: 4,
  follow: 2,
  rested_pct: 0,
  width: 1920,
  height: 1080,
  fps: 25,
};

const ADVICE = {
  id: "",
  camera: "front_door",
  saves: 10,
  can_apply: true,
  needs_restart: false,
  is_hidden: false,
};

const DELAY: Saving = {
  ...ADVICE,
  id: "delay:front_door",
  kind: "delay",
  params: { interval: 2, delay: 1, new_delay: 2 },
};

const DELAY_DONE: SavingDone = {
  id: DELAY.id,
  kind: "delay",
  camera: "front_door",
  params: DELAY.params,
  changed_at: Date.now() / 1000 - 600,
  needs_restart: false,
  is_pending: false,
  cost_before: 26,
  cost_now: 5.2,
};

const STREAM: Extract<Saving, { kind: "stream" }> = {
  ...ADVICE,
  id: "stream:backyard",
  camera: "backyard",
  kind: "stream",
  saves: 15,
  can_apply: false,
  needs_restart: true,
  params: {
    width: 2560,
    height: 1440,
    detect_width: 1280,
    detect_height: 720,
    has_looked: false,
  },
};

/** Stands in for the server, whose answer follows what somebody does. */
class FakeTuneUp {
  answer: TuneUp;
  /** What was asked of the server, in this order. */
  requests: [string, unknown][] = [];
  /** What becomes of it. */
  onRequest: (path: string, body: { id?: string; camera?: string }) => void =
    () => {};

  constructor(answer: Partial<TuneUp>) {
    this.answer = {
      updated_at: Date.now() / 1000,
      minutes: 4.2,
      server: SERVER,
      cameras: {
        front_door: COSTS,
        backyard: { ...COSTS, video: 2, rested_pct: 83.6, fps: 15 },
      },
      advice: [],
      changes: [],
      ...answer,
    };
  }

  async install(page: Page) {
    await page.route("**/api/tune_up", (route) =>
      route.fulfill({ json: this.answer }),
    );
    await page.route("**/api/tune_up/*", async (route) => {
      const path = route.request().url().split("/").pop()!;
      const body = route.request().postDataJSON();
      this.requests.push([path, body]);

      try {
        this.onRequest(path, body);
        await route.fulfill({ json: { success: true } });
      } catch (error) {
        await route.fulfill({
          status: 400,
          json: { success: false, message: (error as Error).message },
        });
      }
    });
  }
}

async function openTuneUp(app: FrigateApp, answer: Partial<TuneUp>) {
  const server = new FakeTuneUp(answer);
  await server.install(app.page);
  await app.goto(TAB);
  await expect(systemTab(app, "Tune-up")).toHaveAttribute("data-state", "on");
  return server;
}

test.describe("System — tune-up tab @medium @mobile", () => {
  test("tells where the CPU time goes", async ({ frigateApp }) => {
    const { page } = frigateApp;
    await openTuneUp(frigateApp, {});

    // in percent of both cores
    await expect(page.getByTestId("frigate-share")).toHaveText(
      "30%goes to Frigate",
    );
    await expect(
      page.getByTestId("server-parts").getByRole("listitem"),
    ).toHaveText([
      "Video11%",
      "Detection4.0%",
      "Tracking2.0%",
      "Rest of Frigate13%",
      "Other programs30%",
      "Free40%",
    ]);
    await expect(
      page.getByText("2 cores · average of the last 4 minutes"),
    ).toBeVisible();

    // what takes most comes first
    const cameras = page.locator('[data-testid^="camera-costs-"]');
    await expect(cameras).toHaveCount(2);
    await expect(cameras.nth(0)).toContainText("Front Door13%");
    await expect(cameras.nth(0)).toContainText("1920×1080, 25 fps");
    await expect(cameras.nth(0)).not.toContainText("rested");
    await expect(cameras.nth(1)).toContainText(
      "1920×1080, 15 fps · rested 84% of the time",
    );

    await expect(page.getByText("go2rtc3.0%")).toBeVisible();
    await expect(page.getByText("Live view and Birdseye1.0%")).toBeVisible();
    await expect(page.getByText("Everything else<0.1%")).toBeVisible();

    await expect(page.getByTestId("server-trouble")).toHaveCount(0);
    await expect(page.getByText("There's nothing left to save.")).toBeVisible();
    await expect(page.getByText("What it brought")).toHaveCount(0);
  });

  test("saves with one click, and shows what it brought", async ({
    frigateApp,
  }) => {
    const { page } = frigateApp;
    const server = await openTuneUp(frigateApp, { advice: [DELAY] });
    server.onRequest = () => {
      server.answer.advice = [];
      server.answer.changes = [
        { ...DELAY_DONE, changed_at: Date.now() / 1000, cost_now: null },
      ];
    };

    const saving = page.getByTestId("saving-delay:front_door");
    await expect(saving).toContainText("One every 2 s, 1 s allowed");
    await expect(saving).toContainText("saves 5.0%");
    await saving.getByRole("button", { name: "Allow 2 s: Front Door" }).click();

    await expect(
      page.getByText("What it brings is known in about two minutes."),
    ).toBeVisible();
    expect(server.requests).toEqual([["apply", { id: "delay:front_door" }]]);
    await expect(saving).toHaveCount(0);

    const result = page.getByTestId("result-front_door");
    await expect(result).toContainText("13%being measured");
    await expect(result).toContainText("Delay of up to 2 s allowed");
    // the button that had it is gone
    await expect(page.locator(":focus")).toContainText(
      "There's nothing left to save.",
    );

    // the page asks for news by itself
    server.answer.changes = [DELAY_DONE];
    await expect(result).toContainText("13%2.6%", { timeout: 15_000 });
    await expect(result).toContainText("10m ago");
  });

  test("looks for a smaller stream before it's used", async ({
    frigateApp,
  }) => {
    const { page } = frigateApp;
    await installWsFrameCapture(page);
    const server = await openTuneUp(frigateApp, { advice: [STREAM] });
    server.onRequest = (path) => {
      if (path === "find_stream") {
        const params = { new_width: 640, new_height: 360, has_looked: true };
        server.answer.advice = [
          {
            ...STREAM,
            can_apply: true,
            params: { ...STREAM.params, ...params },
          },
        ];
        return;
      }

      server.answer.advice = [];
      server.answer.changes = [
        {
          id: STREAM.id,
          kind: "stream",
          camera: "backyard",
          params: { ...STREAM.params, new_width: 640, new_height: 360 },
          changed_at: Date.now() / 1000,
          needs_restart: true,
          is_pending: true,
          cost_before: 30,
          cost_now: null,
        },
      ];
    };

    const saving = page.getByTestId("saving-stream:backyard");
    await expect(saving).toContainText("2560×1440");
    await saving
      .getByRole("button", { name: "Look for one: Backyard" })
      .click();

    await expect(saving).toContainText("2560×1440 → 640×360");
    // it has fewer pixels than detection works with now
    await expect(page.getByTestId("savings-stream")).toContainText(
      "What is far away gets harder to recognize, though.",
    );
    await saving
      .getByRole("button", { name: "Use the smaller one: Backyard" })
      .click();

    const result = page.getByTestId("result-backyard");
    await expect(result).toContainText("15%after the restart");
    await expect(result).toContainText("Detection uses 640×360");
    expect(server.requests).toEqual([
      ["find_stream", { camera: "backyard" }],
      ["apply", { id: "stream:backyard" }],
    ]);

    await expect(
      page.getByText("1 change takes effect after a restart."),
    ).toBeVisible();
    await page.getByRole("button", { name: "Restart Frigate" }).click();
    await page
      .getByRole("alertdialog")
      .getByRole("button", { name: "Restart", exact: true })
      .click();
    await waitForWsFrame(page, (frame) => frame.includes("restart"), {
      message: "the server should be asked to restart",
    });
  });

  test("leads to the settings if there's no smaller stream", async ({
    frigateApp,
  }) => {
    const { page } = frigateApp;
    const server = await openTuneUp(frigateApp, {
      advice: [STREAM, { ...STREAM, id: "stream:garage", camera: "garage" }],
    });
    server.onRequest = (_, { camera }) => {
      if (camera === "backyard") {
        throw new Error("The camera doesn't answer");
      }

      server.answer.advice = server.answer.advice.map((saving) =>
        saving.kind === "stream" && saving.camera === camera
          ? { ...saving, params: { ...saving.params, has_looked: true } }
          : saving,
      );
    };

    await page.getByRole("button", { name: "Check all 2 cameras" }).click();

    // one that's off says nothing about the other
    await expect(page.getByText("Backyard doesn't answer.")).toBeVisible();
    const garage = page.getByTestId("saving-stream:garage");
    await expect(garage).toContainText("2560×1440, no smaller one found");
    expect(server.requests.map(([, body]) => body)).toEqual([
      { camera: "backyard" },
      { camera: "garage" },
    ]);
    await expect(
      page.getByRole("button", { name: "Look for one: Backyard" }),
    ).toBeEnabled();

    await expect(
      garage.getByRole("link", { name: "Enter its address" }),
    ).toHaveAttribute("href", "/settings?page=cameraFfmpeg&camera=garage");
  });

  test("does the same for several cameras at once", async ({ frigateApp }) => {
    const { page } = frigateApp;
    const rest = (camera: string, saves: number): Saving => ({
      ...ADVICE,
      id: `rest:${camera}`,
      camera,
      kind: "rest",
      saves,
      params: { delay: 1 },
    });
    const server = await openTuneUp(frigateApp, {
      advice: [
        DELAY,
        rest("backyard", 9),
        rest("garage", 8),
        { ...rest("front_door", 7), is_hidden: true },
      ],
    });
    server.onRequest = (_, { id }) => {
      server.answer.advice = server.answer.advice.filter(
        (saving) => saving.id !== id,
      );
    };

    // together they save more than what saves most by itself
    const groups = page.locator('section[data-testid^="savings-"]');
    await expect(groups).toHaveCount(2);
    await expect(groups.nth(0)).toContainText(
      "Let cameras rest while nothing moves",
    );

    await page.getByRole("button", { name: "Do it for all 2 cameras" }).click();

    await expect(groups).toHaveCount(1);
    expect(server.requests).toEqual([
      ["apply", { id: "rest:backyard" }],
      ["apply", { id: "rest:garage" }],
    ]);
  });

  test("takes changes back", async ({ frigateApp }) => {
    const { page } = frigateApp;
    const stream: SavingDone = {
      ...DELAY_DONE,
      id: "stream:front_door",
      kind: "stream",
      params: { ...STREAM.params, new_width: 640, new_height: 360 },
      needs_restart: true,
      cost_before: 6,
      cost_now: 4,
    };
    const server = await openTuneUp(frigateApp, {
      changes: [stream, DELAY_DONE],
    });
    server.onRequest = (_, { id }) => {
      if (id === "delay:front_door") {
        throw new Error("The settings have been changed since then.");
      }

      server.answer.changes = [{ ...DELAY_DONE, cost_now: null }];
    };

    // from before the first change to after the last one
    const result = page.getByTestId("result-front_door");
    await expect(result).toContainText("13%2.0%");

    await result
      .getByRole("button", {
        name: "Undo: Detection uses 640×360, Front Door",
      })
      .click();
    await expect(
      page.getByText("Restart Frigate to apply your changes."),
    ).toBeVisible();
    await expect(result).toContainText("being measured");

    await result.getByRole("button", { name: /^Undo: Delay/ }).click();
    await expect(
      page.getByText("The settings have been changed since then."),
    ).toBeVisible();
    await expect(page.getByTestId("change-delay:front_door")).toBeVisible();
  });

  test("hides what somebody doesn't want", async ({ frigateApp }) => {
    const { page } = frigateApp;
    const server = await openTuneUp(frigateApp, { advice: [DELAY] });
    server.onRequest = (path, body) => {
      expect(path).toBe("hidden");
      server.answer.advice = [
        { ...DELAY, is_hidden: (body as { is_hidden: boolean }).is_hidden },
      ];
    };

    const saving = page.getByTestId("saving-delay:front_door");
    await page
      .getByRole("button", { name: "Don't suggest this anymore: Front Door" })
      .click();
    await expect(saving).toHaveCount(0);
    await expect(page.getByText("There's nothing else to save.")).toBeVisible();

    const hidden = page.getByRole("button", { name: "1 hidden suggestion" });
    await expect(hidden).toHaveAttribute("aria-expanded", "false");
    await hidden.click();
    await saving
      .getByRole("button", { name: "Suggest this again: Front Door" })
      .click();

    await expect(hidden).toHaveCount(0);
    await expect(saving).toBeVisible();
    expect(server.requests.map(([, body]) => body)).toEqual([
      { id: "delay:front_door", is_hidden: true },
      { id: "delay:front_door", is_hidden: false },
    ]);
  });

  test("says what only somebody at the camera can do", async ({
    frigateApp,
  }) => {
    const { page } = frigateApp;
    await frigateApp.installDefaults({
      config: {
        cameras: { backyard: { webui_url: "http://192.0.2.7/video" } },
      } as never,
    });
    await openTuneUp(frigateApp, {
      advice: [
        {
          ...ADVICE,
          id: "keyframes:backyard",
          kind: "keyframes",
          camera: "backyard",
          can_apply: false,
          params: { interval: 10, fps: 15 },
        },
        {
          ...ADVICE,
          id: "camera_fps:garage",
          kind: "camera_fps",
          camera: "garage",
          can_apply: false,
          saves: 5,
          params: { fps: 30, new_fps: 15, is_recorded: true },
        },
        {
          ...ADVICE,
          id: "model",
          kind: "model",
          camera: null,
          can_apply: false,
          saves: 3,
          params: {},
        },
      ],
    });

    const keyframes = page.getByTestId("savings-keyframes");
    await expect(keyframes).toContainText(
      "Now every 10 s. One second is an interval of 15",
    );
    await expect(
      keyframes.getByRole("link", { name: "Open the camera's page" }),
    ).toHaveAttribute("href", "http://192.0.2.7/video");

    const cameraFps = page.getByTestId("savings-camera_fps");
    await expect(cameraFps).toContainText("30 fps now, 15 are enough");
    await expect(cameraFps).toContainText("Recordings get less smooth, too.");
    // nobody knows where its page is
    await expect(cameraFps.getByRole("link")).toHaveCount(0);

    const model = page.getByTestId("savings-model");
    await expect(model).toContainText("All cameras");
    await expect(
      model.getByRole("link", { name: "Detection models" }),
    ).toHaveAttribute("href", "/settings?page=systemDetectorsAndModel");
  });

  test("tells why Frigate gets too little time", async ({ frigateApp }) => {
    const { page } = frigateApp;
    const trouble = page.getByTestId("server-trouble");

    await openTuneUp(frigateApp, {
      server: { ...SERVER, short_pct: 40, total: 190 },
    });
    await expect(trouble).toContainText(
      "Other programs left too little for Frigate 40% of the time.",
    );
    await expect(trouble).toContainText("cpu_shares: 2048");
    await expect(
      trouble.getByRole("link", { name: "More about Frigate's share" }),
    ).toHaveAttribute(
      "href",
      /\/guides\/cpu-saver#giving-frigate-a-larger-share$/,
    );

    await openTuneUp(frigateApp, {
      server: { ...SERVER, short_pct: 40, total: 190, frigate: 180 },
    });
    await page.reload();
    await expect(trouble).toContainText(
      "The cameras needed more than this server has 40% of the time.",
    );

    await openTuneUp(frigateApp, {
      server: { ...SERVER, cores: 8, limit: 1.5, held_back: 12, short_pct: 40 },
    });
    await page.reload();
    await expect(trouble).toContainText(
      "Frigate had to wait 12% of the time, because its container may only use 1.5 cores at once.",
    );
    await expect(
      page.getByText("8 cores · Frigate may use 1.5 cores at once"),
    ).toBeVisible();
  });

  test("waits for the first numbers", async ({ frigateApp }) => {
    const { page } = frigateApp;
    const server = await openTuneUp(frigateApp, {
      updated_at: null,
      minutes: 0,
      server: null,
      cameras: {},
    });
    await expect(page.getByText("Frigate has just started.")).toBeVisible();

    server.answer = new FakeTuneUp({}).answer;
    await expect(page.getByTestId("frigate-share")).toBeVisible({
      timeout: 15_000,
    });
    await expect(page.getByText("Frigate has just started.")).toHaveCount(0);
  });

  test("says so if the server doesn't answer", async ({ frigateApp }) => {
    const { page } = frigateApp;
    await page.route("**/api/tune_up", (route) =>
      route.fulfill({ status: 500 }),
    );
    await frigateApp.goto(TAB);

    await expect(
      page.getByText("The server doesn't tell what takes its CPU time."),
    ).toBeVisible();
  });

  test("fits, with what can be done before the details", async ({
    frigateApp,
  }) => {
    const { page, isMobile } = frigateApp;
    await openTuneUp(frigateApp, {
      server: { ...SERVER, short_pct: 40, total: 190 },
      advice: [DELAY, STREAM],
      changes: [{ ...DELAY_DONE, id: "rest:front_door" }],
    });

    const [savings, costs] = await Promise.all(
      ["Ways to save", "What Frigate uses it for"].map(async (title) => {
        const heading = page.getByText(title, { exact: true });
        await expect(heading).toBeVisible();
        return (await heading.boundingBox())!;
      }),
    );

    if (isMobile) {
      expect(savings.y).toBeLessThan(costs.y);
    } else {
      expect(savings.x).toBeGreaterThan(costs.x);
    }

    const tooWide = await page.evaluate(() =>
      [...document.querySelectorAll("#pageRoot *")]
        .filter((element) => {
          const { right, width } = element.getBoundingClientRect();
          return width > 0 && right > window.innerWidth + 1;
        })
        // the strip of tabs keeps a copy of them all to measure it
        .filter((element) => !element.closest("[inert]"))
        .map((element) => element.outerHTML.slice(0, 120)),
    );
    expect(tooWide).toEqual([]);
  });

  test("the CPU load in the status bar leads there", async ({ frigateApp }) => {
    const { page, isMobile } = frigateApp;
    test.skip(isMobile, "There's no status bar on phones");
    await frigateApp.installDefaults({
      stats: statsFactory({
        cpu_usages: {
          "frigate.full_system": {
            cmdline: "",
            cpu: "42.0",
            cpu_average: "40.0",
            mem: "30.0",
          },
        },
      } as never),
    });
    await new FakeTuneUp({}).install(page);
    await frigateApp.goto("/");

    await page.getByRole("link", { name: "CPU 42%" }).click();
    await expect(page.getByTestId("frigate-share")).toBeVisible();
  });
});

test.describe("What the tune-up calculates @medium @mobile", () => {
  test("percentages can be compared", () => {
    const shares = [0, 0.004, 0.05, 1, 9.94, 9.96, 13.4, 100].map((share) =>
      formatShare(share, "en"),
    );
    expect(shares).toEqual([
      "0%",
      "<0.1%",
      "0.1%",
      "1.0%",
      "9.9%",
      "10%",
      "13%",
      "100%",
    ]);
    expect(formatShare(1.25, "de")).toBe("1,3\u00a0%");
  });

  test("the way that saves most comes first", () => {
    const groups = groupSavings([
      STREAM,
      DELAY,
      { ...DELAY, id: "delay:garage", camera: "garage" },
    ]);
    expect(
      groups.map(({ kind, savings }) => [kind, savings.map(({ id }) => id)]),
    ).toEqual([
      ["delay", ["delay:front_door", "delay:garage"]],
      ["stream", ["stream:backyard"]],
    ]);
  });

  test("all changes of a camera are looked at together", () => {
    const later: SavingDone = {
      ...DELAY_DONE,
      id: "detect_fps:front_door",
      kind: "detect_fps",
      params: { fps: 10, new_fps: 5 },
      needs_restart: true,
      is_pending: true,
      cost_before: 5.2,
      cost_now: null,
    };

    // what waits for a restart changes nothing about what's in use
    expect(getResults([later, DELAY_DONE])).toMatchObject([
      { camera: "front_door", before: 26, now: 5.2 },
    ]);
    expect(getResults([later])[0].now).toBe("pending");
    expect(getResults([{ ...later, is_pending: false }])[0].now).toBe(
      "measuring",
    );
  });

  test("small parts of Frigate are put together", () => {
    const { parts, others } = getLargestParts(
      { a: 1, b: 7, c: 3, d: 2, e: 6, f: 0.1 },
      0.5,
    );
    expect(parts.map(([name]) => name)).toEqual(["b", "e", "c", "d"]);
    expect(others).toBeCloseTo(1.1);
    expect(getLargestParts({ a: 1 }, 0.5).others).toBe(0);
  });
});
