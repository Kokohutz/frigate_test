/**
 * Home Assistant -- MEDIUM tier.
 *
 * Frigate finds the broker of Home Assistant, tries it out, and connects. Then the
 * cameras appear there, with how long somebody stays.
 */
import { readFileSync } from "node:fs";
import type { Page } from "@playwright/test";
import { test, expect, type FrigateApp } from "../../fixtures/frigate-test";
import { configFactory, deepMerge } from "../../fixtures/mock-data/config";
import { viewerProfile } from "../../fixtures/mock-data/profile";
import { CONFIG_SCHEMA } from "../../helpers/second-disk";
import { REDACTED_CREDENTIAL_SENTINEL } from "../../../src/lib/const";
import type {
  BrokerResult,
  FoundHomeAssistant,
  HomeAssistantStatus,
} from "../../../src/types/homeAssistant";

const HOST = "192.168.1.20";
const LOGIN = { user: "frigate", password: "made-up" };

const CONNECTED: HomeAssistantStatus = {
  broker: { state: "connected", problem: null },
  devices: 4,
  entities: 51,
  said_hello: 1_800_000_000,
};

type Home = {
  config?: object;
  status?: Partial<HomeAssistantStatus>;
  found?: Partial<FoundHomeAssistant>;
  results?: BrokerResult[];
};

/** A server with a broker somewhere at home. */
async function openHome(
  app: FrigateApp,
  { config = {}, status = {}, found = {}, results = [] }: Home = {},
) {
  const { page } = app;
  let current = configFactory(config);
  const saved: Record<string, object>[] = [];
  const tested: object[] = [];

  await app.installDefaults({ configSchema: CONFIG_SCHEMA });
  await page.route("**/api/config", (route) =>
    route.fulfill({ json: current }),
  );
  await page.route("**/api/config/set", (route) => {
    const { config_data, requires_restart } = route.request().postDataJSON();
    expect(requires_restart).toBe(0);
    saved.push(structuredClone(config_data));

    if (config_data.mqtt?.password) {
      config_data.mqtt.password = REDACTED_CREDENTIAL_SENTINEL;
    }

    const { cameras } = config_data.home_assistant ?? {};
    current = deepMerge(current, config_data);

    if (cameras) {
      (current as { home_assistant: object }).home_assistant = {
        ...(current as { home_assistant: object }).home_assistant,
        cameras,
      };
    }

    return route.fulfill({ json: { success: true } });
  });
  await page.route("**/api/home_assistant", (route) =>
    route.fulfill({ json: { ...CONNECTED, ...status } }),
  );
  await page.route("**/api/home_assistant/find", (route) =>
    route.fulfill({
      json: { home_assistants: [], brokers: [], networks: [], ...found },
    }),
  );
  await page.route("**/api/home_assistant/test", (route) => {
    tested.push(route.request().postDataJSON());
    return route.fulfill({ json: { result: results.shift() ?? "fine" } });
  });
  await app.goto("/settings?page=homeAssistant");
  return { page, saved, tested };
}

const NOT_SET_UP = { mqtt: { enabled: false, host: "" } };
const SET_UP = {
  mqtt: {
    enabled: true,
    host: HOST,
    port: 1883,
    user: LOGIN.user,
    password: REDACTED_CREDENTIAL_SENTINEL,
  },
  home_assistant: { enabled: true },
};

const button = (page: Page, name: string) =>
  page.getByRole("button", { name, exact: true });

const chip = (page: Page, group: string, name: string) =>
  page
    .getByRole("toolbar", { name: group, exact: true })
    .getByRole("button", { name, exact: true });

async function expectNothingSticksOut(page: Page) {
  const wide = await page.evaluate(
    () => document.documentElement.scrollWidth - window.innerWidth,
  );
  expect(wide).toBeLessThanOrEqual(0);
}

test.describe("Home Assistant @medium @mobile", () => {
  test("is found, tried out, and connected", async ({ frigateApp }) => {
    const { page, saved, tested } = await openHome(frigateApp, {
      config: NOT_SET_UP,
      found: { brokers: [{ host: HOST, port: 1883, needs_login: true }] },
      results: ["login"],
    });
    await expect(page.getByText("What appears there")).toHaveCount(0);
    await expect(button(page, "Connect")).toBeDisabled();

    await button(page, "Find it in my network").click();
    await expect(page.getByText("There's a broker.")).toBeVisible();
    // it's the only one
    await expect(page.getByLabel("Broker address")).toHaveValue(HOST);
    await expect(button(page, `Use ${HOST}`)).toHaveAttribute(
      "aria-pressed",
      "true",
    );

    await page.getByLabel("User", { exact: true }).fill(LOGIN.user);
    await expect(button(page, "Connect")).toBeDisabled();
    await page.getByLabel("Password", { exact: true }).fill("wrong");
    await button(page, "Connect").click();
    await expect(
      page.getByText("The broker doesn't accept this user and password."),
    ).toBeVisible();
    expect(saved).toEqual([]);
    await expectNothingSticksOut(page);

    await page.getByLabel("Password", { exact: true }).fill(LOGIN.password);
    await expect(
      page.getByText("The broker doesn't accept this user and password."),
    ).toHaveCount(0);
    await button(page, "Connect").click();
    await expect(page.getByText(`Connected to ${HOST}`)).toBeVisible();
    const login = { host: HOST, port: 1883, ...LOGIN };
    expect(tested).toEqual([{ ...login, password: "wrong" }, login]);
    expect(saved).toEqual([
      { mqtt: { enabled: true, ...login }, home_assistant: { enabled: true } },
    ]);
    await expect(
      page.getByText(
        "Announced to Home Assistant: 4 devices with 51 values and switches.",
      ),
    ).toBeVisible();
  });

  test("without a broker says what's missing", async ({ frigateApp }) => {
    const { page, saved } = await openHome(frigateApp, {
      config: NOT_SET_UP,
      found: { home_assistants: [`http://${HOST}:8123`] },
      results: ["unreachable"],
    });
    await button(page, "Find it in my network").click();
    await expect(
      page.getByText("Home Assistant is there, but no broker answers yet."),
    ).toBeVisible();
    await expect(
      page.getByRole("link", { name: "Open it in Home Assistant" }),
    ).toHaveAttribute(
      "href",
      "https://my.home-assistant.io/redirect/supervisor_addon/?addon=core_mosquitto",
    );

    // it may only be off right now
    await page.getByLabel("Broker address").fill(HOST);
    await button(page, "Connect").click();
    await button(page, "Save anyway").click();
    await expect(page.getByText(`Connected to ${HOST}`)).toBeVisible();
    expect(saved).toHaveLength(1);
    expect(saved[0].mqtt).toEqual({
      ...{ enabled: true, host: HOST, port: 1883 },
      ...{ user: null, password: null },
    });
  });

  test("nothing at home that looks like it", async ({ frigateApp }) => {
    const { page } = await openHome(frigateApp, {
      config: NOT_SET_UP,
      found: { networks: ["192.168.1.0/24", "10.0.0.0/24"] },
    });
    await button(page, "Find it in my network").click();
    await expect(
      page.getByText("Nothing was found in 192.168.1.0/24 and 10.0.0.0/24."),
    ).toBeVisible();
  });

  test("a broker next to Frigate isn't enough", async ({ frigateApp }) => {
    const { page } = await openHome(frigateApp, {
      config: { ...SET_UP, mqtt: { enabled: true, host: "mqtt" } },
      status: { said_hello: null },
    });
    await expect(
      page.getByText("Only programs next to Frigate can reach this broker"),
    ).toBeVisible();
    await expect(
      page.getByRole("link", { name: "Add MQTT in Home Assistant" }),
    ).toBeVisible();

    await button(page, "Change").click();
    // so nobody saves it again
    await expect(page.getByLabel("Broker address")).toHaveValue("");
    await button(page, "Cancel").click();
    await expect(button(page, "Change")).toBeFocused();
  });

  test("the saved password can stay", async ({ frigateApp }) => {
    const { page, tested } = await openHome(frigateApp, {
      config: SET_UP,
      status: { broker: { state: "connecting", problem: "login" } },
    });
    await expect(
      page.getByText(`${HOST} doesn't accept this user and password.`),
    ).toBeVisible();
    await button(page, "Change").click();
    await expect(page.getByLabel("User", { exact: true })).toHaveValue(
      LOGIN.user,
    );
    await expect(page.getByLabel("Password", { exact: true })).toHaveValue("");
    await button(page, "Connect").click();
    await expect(button(page, "Change")).toBeVisible();
    expect(tested).toEqual([
      {
        ...{ host: HOST, port: 1883, user: LOGIN.user },
        password: REDACTED_CREDENTIAL_SENTINEL,
      },
    ]);
  });

  test("local mode keeps it at home", async ({ frigateApp }) => {
    const { page } = await openHome(frigateApp, {
      config: { ...SET_UP, local_mode: true },
      status: { broker: { state: "paused", problem: null } },
    });
    await expect(page.getByText("Local mode keeps Frigate away")).toBeVisible();
    await expect(
      page.getByRole("link", { name: "Open local mode" }),
    ).toHaveAttribute("href", /page=localMode$/);
  });

  test("shows what somebody chooses", async ({ frigateApp }) => {
    const { page, saved } = await openHome(frigateApp, { config: SET_UP });
    await chip(page, "Cameras", "Garage").click();
    await expect.poll(() => saved).toHaveLength(1);
    // all of them again, so that new ones appear, too
    await chip(page, "Cameras", "Garage").click();
    await expect.poll(() => saved).toHaveLength(2);

    await page.getByLabel("Pictures").click();
    await page.getByRole("option", { name: "Every 5 minutes" }).click();
    await expect(page.getByLabel("Pictures")).toHaveText("Every 5 minutes");
    await page.getByLabel("Pictures").click();
    await page.getByRole("option", { name: "None" }).click();
    await expect(page.getByLabel("Pictures")).toHaveText("None");

    await page.getByLabel("Address of Frigate").fill("https://cam.example.com");
    await button(page, "Save").click();
    await expect(button(page, "Save")).toBeDisabled();

    await page.getByRole("radio", { name: "2 minutes" }).click();
    await expect(page.getByRole("radio", { name: "2 minutes" })).toBeChecked();
    await expect(
      page.getByText("Then “Front Door Person stays” turns on"),
    ).toBeVisible();

    await page.getByLabel("Show the cameras in Home Assistant").click();
    await expect(page.getByText("When somebody stays")).toHaveCount(0);
    expect(saved.map(({ home_assistant }) => home_assistant)).toEqual([
      { cameras: ["front_door", "backyard"] },
      { cameras: [] },
      { pictures: true, picture_interval: 300 },
      { pictures: false },
      { address: "https://cam.example.com" },
      { stays: 120 },
      { enabled: false },
    ]);
  });

  test("one camera has to stay", async ({ frigateApp }) => {
    const { page, saved } = await openHome(frigateApp, {
      config: {
        ...SET_UP,
        home_assistant: { enabled: true, cameras: ["garage"], stays: 45 },
      },
    });
    await expect(page.getByRole("radio", { name: "45 seconds" })).toBeChecked();
    await chip(page, "Cameras", "Garage").click();
    await expect(
      page.getByText("At least one camera has to stay."),
    ).toBeVisible();
    expect(saved).toEqual([]);
  });

  test("gets automations and the live video", async ({ frigateApp }) => {
    const { page } = await openHome(frigateApp, {
      config: {
        ...SET_UP,
        go2rtc: { streams: { front_door: ["rtsp://10.0.0.5/live"] } },
        cameras: { front_door: { live: { streams: { Main: "front_door" } } } },
      },
    });
    const link = page.getByRole("link", {
      name: "Add to Home Assistant: Do something when somebody stays",
    });
    const url = new URL((await link.getAttribute("href")) ?? "");
    const blueprint = new URL(url.searchParams.get("blueprint_url") ?? "");
    expect(url.pathname).toBe("/redirect/blueprint_import/");
    expect(blueprint.pathname).toMatch(/\/dev\/web\/public\//);

    // it's the one that comes with the app
    const file = blueprint.pathname.split("/public/")[1];
    const text = readFileSync(
      new URL(`../../../public/${file}`, import.meta.url),
      "utf8",
    );
    expect(text).toContain(`source_url: ${blueprint.href}`);
    const download = page.getByRole("link", {
      name: "Download: Do something when somebody stays",
    });
    await expect(download).toHaveAttribute("href", new RegExp(`/${file}$`));

    await expect(
      page.getByLabel("Address of Front Door", { exact: true }),
    ).toHaveText("rtsp://localhost:8554/front_door");
    await expect(
      page.getByText("Not passed on by go2rtc yet: Backyard and Garage"),
    ).toBeVisible();
    await expectNothingSticksOut(page);
  });

  test("Modal can look when nobody watches", async ({ frigateApp }) => {
    const { page, saved } = await openHome(frigateApp, {
      config: {
        ...SET_UP,
        browser_detection: { on_server: false },
        modal: { enabled: true },
      },
    });
    await expect(
      page.getByText("only learns about people with the next batch"),
    ).toBeVisible();
    await button(page, "Let Modal look right away").click();
    await expect(
      page.getByText("the GPU at Modal wakes up when something moves"),
    ).toBeVisible();
    expect(saved).toEqual([{ modal: { unwatched: true } }]);
  });

  test("tells if nobody looks for people", async ({ frigateApp }) => {
    const { page } = await openHome(frigateApp, {
      config: { ...SET_UP, browser_detection: { on_server: false } },
    });
    await expect(
      page.getByRole("link", { name: "GPU at Modal" }),
    ).toHaveAttribute("href", /page=systemModal$/);
  });

  test("is only for admins", async ({ frigateApp }) => {
    await frigateApp.installDefaults({ profile: viewerProfile() });
    await frigateApp.goto("/settings?page=homeAssistant");
    await expect(
      frigateApp.page.getByText("Ready-made automations"),
    ).toHaveCount(0);
  });
});
