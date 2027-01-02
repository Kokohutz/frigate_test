/**
 * GPUs at Modal: the accounts in the settings, what the Detection tab of the System
 * page tells about them, and that the live view lets the server know it's open.
 */
import { readFileSync } from "node:fs";
import type { Page } from "@playwright/test";
import { test, expect, type FrigateApp } from "../fixtures/frigate-test";
import { openPage } from "../helpers/device-detection";
import type { ModalAccount, ModalState } from "../../src/types/modal";
import type { DetectionWorkers, HelpingDevice } from "../../src/types/stats";

const TAB = "/system#detection";
const SETTINGS = "/settings?page=systemModal";
const CONFIG_SCHEMA = JSON.parse(
  readFileSync("e2e/fixtures/mock-data/config-schema.json", "utf-8"),
);

const ACCOUNT: ModalAccount = {
  name: "home",
  enabled: true,
  has_login: true,
  workspace: "somebody",
  is_ready: true,
  is_outdated: false,
  limit: 30,
  spent: 12.4,
  spent_today: 0.31,
  seconds_left_today: 47 * 60 + 12,
  // 2:40 PM, wherever the test runs
  checked_at: new Date(2030, 0, 2, 14, 40).getTime() / 1000,
  billed: 0,
  problem: null,
  setup: null,
};
const NEW_ACCOUNT: ModalAccount = {
  ...ACCOUNT,
  workspace: null,
  is_ready: false,
  spent: 0,
  spent_today: 0,
  checked_at: null,
};
const STATE: ModalState = {
  enabled: true,
  is_blocked: false,
  is_count_lost: false,
  phase: "asleep",
  account: null,
  gpu: "T4",
  is_watched: false,
  price_per_hour: 0.88,
  // that's still January in America
  renews_at: Date.UTC(2030, 1, 1) / 1000,
  daily_limit: null,
  spent_today: 0.31,
  seconds_today: 65 * 60,
  batch_pause: 1.9 * 60 * 60,
  problem: null,
  paused_until: null,
  live: null,
  accounts: [ACCOUNT],
  batch: null,
  is_batch_wanted: false,
  is_saving: false,
  // 3 PM, wherever the test runs
  next_batch: new Date(2030, 0, 2, 15).getTime() / 1000,
  batches: [
    {
      started_at: new Date(2030, 0, 2, 14).getTime() / 1000,
      finished_at: new Date(2030, 0, 2, 14, 2).getTime() / 1000,
      recordings: 312,
      pictures: 1204,
      found: 4,
      people: 1250,
      dollars: 0.034,
      problem: null,
    },
    {
      started_at: new Date(2030, 0, 2, 13).getTime() / 1000,
      finished_at: new Date(2030, 0, 2, 13, 1).getTime() / 1000,
      recordings: 1,
      pictures: 3,
      found: 0,
      clips: 2,
      people: 0,
      are_people_missing: true,
      plates: 3,
      packages: 2,
      thumbnails: 4000,
      dollars: 0.012,
      problem: null,
    },
    {
      started_at: new Date(2030, 0, 2, 12, 30).getTime() / 1000,
      finished_at: new Date(2030, 0, 2, 12, 31).getTime() / 1000,
      recordings: 0,
      pictures: 0,
      found: 0,
      people: 1,
      are_people_missing: true,
      plates: 0,
      are_plates_missing: true,
      packages: 0,
      are_packages_missing: true,
      are_thumbnails_missing: true,
      dollars: 0.02,
      problem: null,
    },
    {
      started_at: new Date(2030, 0, 2, 12).getTime() / 1000,
      finished_at: new Date(2030, 0, 2, 12, 5).getTime() / 1000,
      recordings: 0,
      pictures: 0,
      found: 0,
      dollars: 0.021,
      problem: "late",
    },
  ],
  listening: {
    enabled: true,
    phase: "asleep",
    recordings: 34,
    sounds: 3,
    spent: 0.0086,
    problem: null,
    paused_until: null,
  },
};
const AWAKE: ModalState = {
  ...STATE,
  phase: "awake",
  account: "home",
  is_watched: true,
  live: {
    rate: 7.4,
    answers: 1530,
    misses: 3,
    work_time: 21,
    answer_time: 96,
  },
};
const RENTED: HelpingDevice = {
  page: "modal",
  user: "",
  is_rented: true,
  kind: "gpu",
  vendor: "NVIDIA T4",
  browser: null,
  system: null,
  is_viewer: false,
  is_watching: false,
  state: "ready",
  rate: 7.4,
  work_time: 21,
  answers: 1530,
  camera: null,
} as unknown as HelpingDevice;

/** Plays frigate/modal_gpu/runner.py. */
class FakeModal {
  requests: string[] = [];

  constructor(public state: ModalState) {}

  async install(page: Page) {
    await page.route("**/api/modal", (route) =>
      route.fulfill({ json: this.state }),
    );
    await page.route("**/api/modal/**", async (route) => {
      const request = route.request();
      const path = new URL(request.url()).pathname.split("/api/modal/")[1];
      this.requests.push(`${request.method()} ${path}`);

      if (path === "batch") {
        this.state = { ...this.state, is_batch_wanted: true };
      } else if (path.startsWith("accounts/")) {
        this.setUp({
          action: request.method() === "POST" ? "publish" : "remove",
          step: request.method() === "POST" ? "sign_in" : "remove",
          started_at: 1,
          finished_at: null,
          problem: null,
          message: "",
        });
      }

      await route.fulfill({ json: { success: true } });
    });
  }

  setUp(setup: ModalAccount["setup"], changes: Partial<ModalAccount> = {}) {
    const [first, ...others] = this.state.accounts;
    this.state = {
      ...this.state,
      accounts: [{ ...first, setup, ...changes }, ...others],
    };
  }
}

function card(page: Page) {
  return page.locator("section, div.rounded-lg").filter({
    has: page.getByTestId("modal-now"),
  });
}

async function openSettings(
  app: FrigateApp,
  modal: FakeModal,
  { isLocal = false } = {},
) {
  await openPage(app, SETTINGS, {
    isLocal,
    mock: async (page) => {
      await page.route("**/api/config/schema.json", (route) =>
        route.fulfill({ json: CONFIG_SCHEMA }),
      );
      await modal.install(page);
    },
  });
}

/** Nothing sticks out, and nothing is cut off sideways. */
async function expectToFit(page: Page) {
  expect(
    await page.evaluate(
      () =>
        document.documentElement.scrollWidth -
        document.documentElement.clientWidth,
    ),
  ).toBeLessThanOrEqual(0);
}

test.describe("System — GPUs at Modal @medium @mobile", () => {
  test("stays out of the way of those who don't use it", async ({
    frigateApp,
  }) => {
    const { page } = frigateApp;
    const modal = new FakeModal({ ...STATE, enabled: false, accounts: [] });
    await openPage(frigateApp, TAB, { mock: (page) => modal.install(page) });

    await expect(page.getByText("Right now")).toBeVisible();
    await expect(page.getByTestId("modal-now")).toHaveCount(0);
  });

  test("tells that it's asleep, what it cost, and how batches went", async ({
    frigateApp,
  }) => {
    const { page } = frigateApp;
    const modal = new FakeModal(STATE);
    await openPage(frigateApp, TAB, { mock: (page) => modal.install(page) });

    await expect(page.getByTestId("modal-now")).toHaveText(
      "The T4 is asleep and costs nothing.",
    );
    await expect(page.getByTestId("modal-today")).toHaveText(
      "$0.31spent today",
    );
    await expect(page.getByRole("meter")).toHaveAttribute(
      "aria-valuetext",
      "$17.60 of $30.00 left until February 1",
    );
    await expect(
      page.getByText(/^Checked with Modal, .*2:40 PM$/),
    ).toBeVisible();
    await expect(
      page.getByText(
        "Spread over the rest of the month, that's 65 minutes of GPU time today. Recordings in which " +
          "something moved are sent about every 1.9 hours.",
      ),
    ).toBeVisible();
    await expect(page.getByText("At most 47 more minutes today")).toBeVisible();
    await expect(
      page.getByText(/The next batch is due at .*3:00 PM/),
    ).toBeVisible();

    const batches = page.getByTestId("modal-batch");
    await expect(batches).toHaveCount(4);
    await expect(batches.nth(0)).toContainText(
      "Found 4 objects that were missed, in 312 recordings. " +
        "Learned what 1,250 people look like.",
    );
    await expect(batches.nth(0)).toContainText("3.4 ¢");
    await expect(batches.nth(1)).toContainText(
      "Checked 1 recording, and nothing was missed. Made 2 smooth copies. " +
        "It couldn't learn what people look like. " +
        "Looked for license plates on 3 vehicles. " +
        "Looked for packages after 2 visits. " +
        "Got 4,000 pictures ready for the search.",
    );
    // it was only about somebody whom live detection had seen
    await expect(batches.nth(2)).toContainText(
      "Learned what 1 person looks like. It couldn't go on after that. " +
        "It couldn't read license plates. It couldn't look for packages. " +
        "It couldn't get pictures ready for the search.",
    );
    await expect(batches.nth(2)).not.toContainText("Checked");
    await expect(batches.nth(3)).toContainText(
      "The machine there didn't wake up in time.",
    );
    await expectToFit(page);
  });

  test("shows how several accounts share the work", async ({ frigateApp }) => {
    const { page } = frigateApp;
    const [first, second] = STATE.batches;
    const modal = new FakeModal({
      ...STATE,
      accounts: [
        ACCOUNT,
        {
          ...ACCOUNT,
          name: "a-second-one-with-quite-a-long-name-40-c",
          workspace: "somebody-else",
          spent: 31.25,
          billed: 1.25,
          seconds_left_today: 0,
          problem: "login",
        },
        {
          ...ACCOUNT,
          name: "third",
          workspace: "nobody",
          checked_at: null,
          spent: 1,
        },
        // it's the same one at Modal
        { ...ACCOUNT, name: "home-again" },
      ],
      seconds_today: 2 * 65 * 60,
      batch_pause: 55 * 60,
      batches: [
        { ...first, account: "third" },
        { ...second, account: "home" },
      ],
    });
    await openPage(frigateApp, TAB, { mock: (page) => modal.install(page) });

    await expect(
      page.getByText(
        "3 accounts have $46.60 left together. Spread over the rest of the month, that's 2.2 hours of GPU " +
          "time today. Recordings in which something moved are sent about every " +
          "55 minutes.",
      ),
    ).toBeVisible();
    await expect(
      page.getByText(
        "The credit is used up. Modal charges $1.25 for this month so far.",
      ),
    ).toBeVisible();
    await expect(
      page.getByText(
        /doesn't accept the token.* The other accounts do its work for now\./,
      ),
    ).toBeVisible();
    await expect(page.getByText("Counted by Frigate, as Modal")).toBeVisible();

    const batches = page.getByTestId("modal-batch");
    await expect(batches.nth(0)).toContainText("third");
    await expect(batches.nth(1)).toContainText("home");
    await expectToFit(page);
  });

  test("tells what a daily limit allows", async ({ frigateApp }) => {
    const { page } = frigateApp;
    const modal = new FakeModal({
      ...STATE,
      ...{ daily_limit: 0.5, spent_today: 0.314, seconds_today: 33 * 60 },
    });
    await openPage(frigateApp, TAB, { mock: (page) => modal.install(page) });

    await expect(page.getByTestId("modal-today")).toHaveText(
      "$0.31spent today, of at most $0.50",
    );
    await expect(
      page.getByText(
        "With at most $0.50 a day, the GPU can work for 33 minutes today.",
      ),
    ).toBeVisible();
    await expectToFit(page);
  });

  test("tells what came out of listening to recordings", async ({
    frigateApp,
  }) => {
    const { page } = frigateApp;
    const modal = new FakeModal(STATE);
    const { listening } = STATE;
    await openPage(frigateApp, TAB, { mock: (page) => modal.install(page) });
    const part = page.getByTestId("modal-listening");

    await expect(part).toContainText(
      "Listened to 34 recordings, 3 sounds recognized.0.86 ¢",
    );
    await expect(part.getByRole("status")).toHaveText(
      "As long as no device listens, a small machine without a GPU does, within a few minutes after something unusual.",
    );
    await expectToFit(page);

    for (const [changes, text] of [
      [{ phase: "awake" }, "It's listening right now."],
      [
        { recordings: 1, sounds: 0 },
        "Listened to 1 recording, nothing recognized.",
      ],
      [{ recordings: 0, sounds: 0, spent: 0 }, "TodayNothing so far."],
      [
        {
          problem: "late",
          paused_until: new Date(2030, 0, 2, 14, 45).getTime() / 1000,
        },
        /didn't wake up in time\. The next attempt is at .*2:45/,
      ],
    ] as const) {
      modal.state = { ...STATE, listening: { ...listening, ...changes } };
      await page.reload();
      await expect(part).toContainText(text);
      await expectToFit(page);
    }

    // it's a matter of the settings, or nobody can pay for it
    for (const changes of [
      { listening: { ...listening, enabled: false } },
      { accounts: [NEW_ACCOUNT] },
    ]) {
      modal.state = { ...STATE, ...changes };
      await page.reload();
      await expect(page.getByTestId("modal-now")).toBeVisible();
      await expect(part).toHaveCount(0);
    }
  });

  test("starts a batch when it's told to", async ({ frigateApp }) => {
    const { page } = frigateApp;
    const modal = new FakeModal(STATE);
    await openPage(frigateApp, TAB, { mock: (page) => modal.install(page) });

    const start = card(page).last().getByRole("button", { name: "Start now" });
    await start.click();
    await expect(start).toBeDisabled();
    await expect.poll(() => modal.requests).toEqual(["POST batch"]);

    modal.state = {
      ...modal.state,
      phase: "awake",
      is_batch_wanted: false,
      batch: { ...STATE.batches[0], recordings: 14, found: 0, people: 0 },
    };
    await expect(page.getByTestId("modal-now")).toContainText(
      "The T4 is awake and goes over recordings.",
    );
    await expect(
      page.getByText("Has looked at 14 recordings so far."),
    ).toBeVisible();

    modal.state = {
      ...modal.state,
      batch: { ...STATE.batches[0], recordings: 14, found: 0, people: 12 },
    };
    await expect(
      page.getByText("Has learned what 12 people look like so far."),
    ).toBeVisible();
    await expect(page.getByTestId("modal-now")).toContainText(
      "The T4 is awake and learns what people look like.",
    );

    modal.state = {
      ...modal.state,
      batch: { ...modal.state.batch!, plates: 1 },
    };
    await expect(
      page.getByText("Has looked for a license plate on 1 vehicle so far."),
    ).toBeVisible();
    await expect(page.getByTestId("modal-now")).toContainText(
      "The T4 is awake and reads license plates.",
    );

    modal.state = {
      ...modal.state,
      batch: { ...modal.state.batch!, packages: 5 },
    };
    await expect(
      page.getByText("Has looked for packages after 5 visits so far."),
    ).toBeVisible();
    await expect(page.getByTestId("modal-now")).toContainText(
      "The T4 is awake and looks for packages.",
    );

    modal.state = {
      ...modal.state,
      batch: { ...modal.state.batch!, thumbnails: 1216 },
    };
    await expect(
      page.getByText("Has got 1,216 pictures ready for the search so far."),
    ).toBeVisible();
    await expect(page.getByTestId("modal-now")).toContainText(
      "The T4 is awake and gets saved pictures ready for the search.",
    );
  });

  test("tells why it wakes up when nobody is watching", async ({
    frigateApp,
  }) => {
    const modal = new FakeModal({ ...STATE, phase: "waking" });
    await openPage(frigateApp, TAB, {
      settings: { modal: { unwatched: true } },
      mock: (page) => modal.install(page),
    });

    const now = frigateApp.page.getByTestId("modal-now");
    await expect(now).toHaveText(
      "The T4 is waking up to see what moves, as nobody is watching.",
    );

    modal.state = { ...modal.state, is_batch_wanted: true };
    await expect(now).toHaveText(
      "The T4 is waking up for a batch of recordings.",
    );

    modal.state = { ...STATE, is_saving: true };
    await expect(now).toContainText("the T4 stays asleep for now");
  });

  test("shows it wake up and take over", async ({ frigateApp }) => {
    const { page } = frigateApp;
    const modal = new FakeModal({
      ...STATE,
      phase: "waking",
      is_watched: true,
    });
    const workers: DetectionWorkers = {
      server_rate: 2,
      cores: 4,
      cameras: {},
      devices: [],
    };
    await openPage(frigateApp, TAB, {
      mock: async (page) => {
        await modal.install(page);
        await page.route("**/api/browser_detection/devices", (route) =>
          route.fulfill({ json: workers }),
        );
      },
    });

    const now = page.getByTestId("modal-now");
    await expect(now).toHaveText(
      "The T4 is waking up. Until then, viewing devices and the server do the work.",
    );

    modal.state = AWAKE;
    workers.devices = [RENTED];
    await expect(now).toContainText(
      "The T4 is awake and looks at live pictures.",
    );
    await expect(now).toContainText("7.4/s · 96 ms until an answer");
    await expect(
      page.getByText("GPU at Modal", { exact: true }).last(),
    ).toBeVisible();
    await expect(
      page.getByText(/^The GPU at Modal takes over \d+% of the work/),
    ).toBeVisible();
    await expectToFit(page);
  });

  test("tells when today's money is used up, and what's wrong", async ({
    frigateApp,
  }) => {
    const { page } = frigateApp;
    const modal = new FakeModal({
      ...STATE,
      accounts: [{ ...ACCOUNT, spent: 30, seconds_left_today: 0 }],
    });
    await openPage(frigateApp, TAB, { mock: (page) => modal.install(page) });

    const now = page.getByTestId("modal-now");
    const midnight = new Date(Date.UTC(2030, 0, 3)).toLocaleTimeString(
      "en-US",
      { hour: "numeric", minute: "2-digit" },
    );
    await expect(now).toHaveText(
      `Today's money is used up. It goes on at ${midnight}.`,
    );
    await expect(page.getByText("Nothing left for today")).toBeVisible();

    // something else may have used all of it
    modal.state = { ...modal.state, seconds_today: 0 };
    await expect(now).toHaveText(
      "The monthly limit is reached. There's new credit on February 1.",
      { timeout: 15_000 },
    );
    await expect(page.getByText(/GPU time today/)).toHaveCount(0);

    modal.state = {
      ...STATE,
      problem: "offline",
      paused_until: new Date(2030, 0, 2, 16, 5).getTime() / 1000,
    };
    await expect(now).toContainText("The server can't reach Modal.", {
      timeout: 15_000,
    });
    await expect(now).toContainText(/The next attempt is at .*4:05 PM\./);
  });
});

test.describe("Settings — GPUs at Modal @medium @mobile", () => {
  test("explains the start", async ({ frigateApp }) => {
    const { page } = frigateApp;
    await openSettings(
      frigateApp,
      new FakeModal({ ...STATE, enabled: false, accounts: [] }),
    );

    await expect(
      page.getByText("Make a token at modal.com. The free plan is enough."),
    ).toBeVisible();
    await expect(
      page.getByRole("link", { name: "Get a token at modal.com" }),
    ).toHaveAttribute("href", "https://modal.com/settings/tokens");
    await expectToFit(page);
  });

  test("sets up an account step by step", async ({ frigateApp }) => {
    const { page } = frigateApp;
    const modal = new FakeModal({ ...STATE, accounts: [NEW_ACCOUNT] });
    await openSettings(frigateApp, modal);

    const account = page.getByTestId("modal-account");
    await expect(account).toContainText("Not set up yet.");
    await account.getByRole("button", { name: "Set up" }).click();
    await expect(
      account.getByRole("button", { name: "Setting up…" }),
    ).toBeDisabled();
    expect(modal.requests).toEqual(["POST accounts/home/publish"]);
    const current = account.locator("[aria-current=step]");
    await expect(current).toHaveText("Sign in");

    modal.setUp({
      ...modal.state.accounts[0].setup!,
      step: "publish",
    });
    await expect(current).toHaveText("Publish the program");
    await expect(account).toContainText("That can take ten minutes");
    await expectToFit(page);

    modal.setUp(
      {
        ...modal.state.accounts[0].setup!,
        step: "key",
        finished_at: 2,
        problem: "login",
        message: "Token validation failed",
      },
      {},
    );
    await expect(account.getByRole("alert")).toContainText(
      "Modal doesn't accept the token or the key.",
    );
    await expect(account.getByRole("alert")).toContainText(
      "Token validation failed",
    );

    modal.setUp(null, { is_ready: true, workspace: "somebody" });
    await expect(account).toContainText("Ready, in the workspace somebody", {
      timeout: 15_000,
    });
    await expect(account.getByRole("meter")).toBeVisible();
  });

  test("removes the program again", async ({ frigateApp }) => {
    const { page } = frigateApp;
    const modal = new FakeModal(STATE);
    await openSettings(frigateApp, modal);

    const account = page.getByTestId("modal-account");
    await account.getByRole("button", { name: "Remove from Modal" }).click();
    await expect(
      account.getByRole("button", { name: "Removing…" }),
    ).toBeDisabled();
    expect(modal.requests).toEqual(["DELETE accounts/home/publish"]);
  });

  test("offers nothing in local mode, and says so", async ({ frigateApp }) => {
    const { page } = frigateApp;
    const modal = new FakeModal({
      ...STATE,
      is_blocked: true,
      is_count_lost: true,
    });
    await openSettings(frigateApp, modal, { isLocal: true });

    const account = page.getByTestId("modal-account");
    await expect(account).toContainText("Local mode is on");
    await expect(
      account.getByRole("button", { name: "Set up again" }),
    ).toBeDisabled();
    await expect(
      page.getByText(/The file with the costs so far is damaged/),
    ).toBeVisible();
  });

  test("has a daily limit if somebody wants one", async ({ frigateApp }) => {
    const { page } = frigateApp;
    const saved: { config_data?: { modal?: object } }[] = [];
    const modal = new FakeModal(STATE);
    await openSettings(frigateApp, modal);
    await page.route("**/api/config/set", (route) => {
      saved.push(route.request().postDataJSON());
      return route.fulfill({ json: { success: true, message: "Saved" } });
    });

    // that's where one looks when choosing it
    await expect(
      page.getByText(/GPU time today\..* So far, today has cost \$0\.31\.$/),
    ).toBeVisible();

    const isLimited = page.getByRole("switch", { name: "Daily limit ($)" });
    await expect(isLimited).not.toBeChecked();
    await isLimited.click();
    const limit = page.getByRole("textbox", { name: "Daily limit ($)" });
    await expect(limit).toHaveValue("1");
    await limit.fill("0.5");
    await expectToFit(page);
    await page.getByRole("button", { name: "Save", exact: true }).click();
    await expect.poll(() => saved.length).toBeGreaterThan(0);
    expect(saved[0].config_data?.modal).toMatchObject({ daily_limit: 0.5 });
  });

  test("can do without listening to recordings", async ({ frigateApp }) => {
    const { page } = frigateApp;
    const saved: { config_data?: { modal?: object } }[] = [];
    await openSettings(frigateApp, new FakeModal(STATE));
    await page.route("**/api/config/set", (route) => {
      saved.push(route.request().postDataJSON());
      return route.fulfill({ json: { success: true, message: "Saved" } });
    });

    const isListening = page.getByRole("switch", {
      name: "Listen to recordings",
    });
    await expect(isListening).toBeChecked();
    await isListening.click();
    await expectToFit(page);
    await page.getByRole("button", { name: "Save", exact: true }).click();
    await expect.poll(() => saved.length).toBeGreaterThan(0);
    expect(saved[0].config_data?.modal).toMatchObject({ sounds: false });
  });

  test("saves an account with its limit", async ({ frigateApp }) => {
    const { page } = frigateApp;
    const saved: unknown[] = [];
    await openSettings(
      frigateApp,
      new FakeModal({ ...STATE, enabled: false, accounts: [] }),
    );
    await page.route("**/api/config/set", (route) => {
      saved.push(route.request().postDataJSON());
      return route.fulfill({ json: { success: true, message: "Saved" } });
    });

    await page.getByRole("button", { name: "Add", exact: true }).click();
    await page.getByLabel("Token ID").fill("ak-made-up");
    await page.getByLabel("Token secret").fill("as-made-up");
    await expect(page.getByLabel("Token secret")).toHaveAttribute(
      "type",
      "password",
    );
    await expectToFit(page);
    await page.getByRole("button", { name: "Save", exact: true }).click();
    await expect.poll(() => saved.length).toBeGreaterThan(0);
    expect(JSON.stringify(saved[0])).toContain("ak-made-up");
  });
});
