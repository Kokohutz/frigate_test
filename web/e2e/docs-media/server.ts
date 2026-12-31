/** Everything else that the Frigate of the made-up home answers: how it's doing. */
import type { Page } from "@playwright/test";
import { AUTOMATIC_CLIPS } from "../../src/types/export";
import type { Connection } from "../../src/types/localMode";
import type { SecondDiskStatus } from "../../src/types/secondDisk";
import type { RestStats } from "../../src/types/stats";
import { PROGRESS } from "../helpers/device-detection";
import { twoDisks } from "../helpers/second-disk";
import { HabitServer, someHabits } from "../helpers/unusual";
import {
  madeUpServer,
  MOMENTS,
  type MomentName,
  NOW,
  reviewItems,
  savedClips,
  savedObjects,
  walks,
} from "./day";
import type { CameraName } from "./home";

const HOUR = 3600;
const DAY = 24 * HOUR;
const GIB = 1024;

/** Everything that has happened, the newest first. */
export const ALL = (Object.keys(MOMENTS) as MomentName[]).sort(
  (a, b) => MOMENTS[a].ago - MOMENTS[b].ago,
);

const VERSION = "0.19.0";
const CAMERAS: CameraName[] = ["front_door", "garage", "backyard"];

const FIRST_DISK = { total: 500 * GIB, used: 240 * GIB, free: 260 * GIB };

const resting = (rested_pct: number): RestStats => ({
  ...{ obstacle: null, resting: true, rested_pct, keyframe_interval: 2 },
  ...{ awake_cpu: 1.7, resting_cpu: 0.9 },
});
const awake: RestStats = {
  ...{ ...resting(0), obstacle: "keyframes", resting: false },
  ...{ awake_cpu: 11.2, resting_cpu: 0 },
};

export const STATS = {
  cpu_usages: {
    "frigate.full_system": { cpu: "21.0", mem: "38.0" },
  } as never,
  cameras: {
    front_door: { rest: awake },
    garage: { rest: resting(82) },
    backyard: { rest: resting(94) },
  } as never,
  detectors: { cpu: { inference_speed: 4.2 } },
  service: {
    ...{ uptime: 12.4 * DAY, last_updated: NOW, mqtt_connected: true },
    ...{ version: VERSION, latest_version: VERSION },
    storage: {
      "/media/frigate/recordings": { ...FIRST_DISK, mount_type: "ext4" },
    },
  },
};

/** A week on the first disk, and a month on the second one: 1.25 GiB an hour. */
function disks(): SecondDiskStatus {
  const { first, second, ...others } = twoDisks();
  return {
    ...others,
    first: {
      ...{ ...first, size: 210 * GIB, oldest: NOW - 7 * DAY, newest: NOW },
      space: { ...first.space, ...FIRST_DISK },
    },
    second: {
      ...{ ...second!, size: 900 * GIB },
      ...{ oldest: NOW - 37 * DAY, newest: NOW - 7 * DAY },
    },
  };
}

const RECORDED = {
  front_door: { bandwidth: 512, usage: 86_016, usage_percent: 40 },
  garage: { bandwidth: 400, usage: 67_200, usage_percent: 31 },
  backyard: { bandwidth: 368, usage: 61_824, usage_percent: 29 },
};

const TABLET = {
  ...{ id: 1, page: "tablet", user: "mia", is_rented: false },
  ...{ kind: "gpu", vendor: "apple", tracks: ["front_door", "garage"] },
  ...{ browser: "Safari", system: "iPadOS", connected_at: NOW - HOUR },
  ...{ status: "ready", rate: 6, answers: 21_600, misses: 0 },
  ...{ work_time: 8.4, answer_time: 31 },
};

const CHECKED = {
  front_door: { done: 1840, total: 1902 },
  garage: { done: 1211, total: 1356 },
  backyard: { done: 702, total: 1024 },
};

const TUNE_UP = {
  ...{ updated_at: NOW, minutes: 14 },
  server: {
    ...{ cores: 2, limit: 2, held_back: 0, total: 42, frigate: 35 },
    short_pct: 0,
    parts: { go2rtc: 3.1, main: 6.2, output: 1.4, recording: 0.4 },
  },
  cameras: {
    front_door: {
      ...{ video: 11.2, look: 4.6, follow: 2.1, rested_pct: 0 },
      ...{ width: 2560, height: 1440, fps: 25 },
    },
    garage: {
      ...{ video: 1.4, look: 1.9, follow: 0.8, rested_pct: 82 },
      ...{ width: 640, height: 360, fps: 10 },
    },
    backyard: {
      ...{ video: 0.9, look: 0.7, follow: 0.4, rested_pct: 94 },
      ...{ width: 640, height: 360, fps: 10 },
    },
  },
  advice: [
    {
      ...{ id: "delay:front_door", camera: "front_door", kind: "delay" },
      ...{ saves: 8.3, can_apply: true, needs_restart: false },
      ...{ is_hidden: false, params: { interval: 2, delay: 1, new_delay: 2 } },
    },
  ],
  changes: [
    {
      ...{ id: "delay:garage", kind: "delay", camera: "garage" },
      ...{ params: { interval: 2, delay: 1, new_delay: 2 } },
      ...{ changed_at: NOW - 2 * HOUR, needs_restart: false },
      ...{ is_pending: false, cost_before: 15.9, cost_now: 4.1 },
    },
  ],
};

/** The first one that has something left answers. */
const POOL = {
  ...{ provider: "router", model: "", roles: ["descriptions"] },
  router: {
    ...{ strategy: "priority", cooldown_seconds: 60, max_attempts: 3 },
    accounts: [
      { name: "Gaming PC", provider: "ollama", model: "gemma3" },
      { name: "Mia", provider: "gemini", model: "gemini-2.5-flash" },
      { name: "Sam", provider: "gemini", model: "gemini-2.5-flash" },
    ].map((account) => ({ ...account, enabled: true })),
  },
};

/** Whom this Frigate talks to. */
const CONNECTIONS: Connection[] = [
  ...POOL.router.accounts.map(({ name, provider }): Connection => {
    const isHome = provider === "ollama";
    return {
      ...{ kind: "genai", is_blocked: !isHome, name, pool: "pool" },
      place: isHome ? "home" : "internet",
      host: isHome ? "192.168.1.30" : "generativelanguage.googleapis.com",
    };
  }),
  {
    ...{ kind: "mqtt", is_blocked: false, name: null, pool: null },
    ...{ place: "home", host: "homeassistant.local" },
  },
  ...(
    [
      ["telegram", true],
      ["push", false],
      ["version_check", false],
    ] as const
  ).map(([kind, is_blocked]) => ({
    ...{ kind, is_blocked, name: null, pool: null, place: null, host: null },
  })),
];

const CLIPS_CASE = {
  ...{ id: AUTOMATIC_CLIPS, name: "Automatic clips", description: "" },
  ...{ created_at: NOW - 30 * DAY, updated_at: NOW - 30 * DAY },
};

export function answer(page: Page, path: string, json: unknown) {
  return page.route(`**/api/${path}`, (route) => route.fulfill({ json }));
}

/**
 * Answer whatever the pages ask, apart from what the cameras show.
 *
 * @param settings Further ones, as in config.yml
 */
export async function installServer(page: Page, settings = {}) {
  await madeUpServer({ genai: { pool: POOL }, ...settings }).install(page);
  await answer(page, "config/raw_paths", { genai: { pool: POOL } });
  await answer(page, "genai/models", {
    pool: {
      ...{ models: [], roles: POOL.roles, supports_transcription: false },
      ...{ supports_toggleable_thinking: false, supports_embeddings: false },
      model_capabilities: {},
    },
  });
  await new HabitServer(someHabits()).install(page);

  const count = (severity: string) =>
    ALL.filter((name) => MOMENTS[name].severity === severity).length;
  await answer(page, "review?*", reviewItems(ALL));
  await answer(page, "review/summary?*", {
    last24Hours: {
      ...{ reviewed_alert: 0, reviewed_detection: 0 },
      ...{ total_alert: count("alert"), total_detection: count("detection") },
    },
  });
  await page.route("**/api/events?*", (route) => {
    const { searchParams } = new URL(route.request().url());
    const limit = Number(searchParams.get("limit") ?? ALL.length);
    return route.fulfill({ json: savedObjects(ALL.slice(0, limit)) });
  });
  await answer(page, "*/objects**", walks());
  await answer(page, "exports**", savedClips(ALL));
  await answer(page, "cases", [CLIPS_CASE]);

  await answer(page, "browser_detection/devices", {
    ...{ server_rate: 3.2, devices: [TABLET] },
  });
  await answer(page, "second_look", {
    ...{ ...PROGRESS, cameras: CHECKED, total_found: 3 },
  });
  await answer(page, "recordings/storage", RECORDED);
  await answer(page, "second_disk", disks());
  await answer(page, "tune_up", TUNE_UP);
  await answer(page, "local_mode", { connections: CONNECTIONS });

  // they know that a better player needs go2rtc
  const checks = CAMERAS.map((name) => ({
    id: `config:live:no-go2rtc-stream:camera.${name}`,
    muted_at: NOW - DAY,
  }));
  await answer(page, "notices/muted_checks", checks);
  // this is also where the pages get the server's time from
  await page.route("**/api/version", (route) =>
    route.fulfill({
      ...{ contentType: "text/plain", body: VERSION },
      headers: { date: new Date(NOW * 1000).toUTCString() },
    }),
  );
}
