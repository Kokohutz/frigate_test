/** A server with one disk for recordings, or with two. */
import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import { fileURLToPath } from "node:url";
import type { Page } from "@playwright/test";
import {
  configFactory,
  type BASE_CONFIG,
  type DeepPartial,
} from "../fixtures/mock-data/config";
import type {
  DiskSpace,
  FolderCheck,
  FoundDisk,
  SecondDiskStatus,
} from "../../src/types/secondDisk";

/** What the pages of the settings are made from. */
export const CONFIG_SCHEMA = JSON.parse(
  readFileSync(
    resolve(
      fileURLToPath(import.meta.url),
      "../../fixtures/mock-data/config-schema.json",
    ),
    "utf-8",
  ),
);

export const FOLDER = "/media/second_disk";

/** At noon in UTC. */
export const TODAY = Date.UTC(2026, 6, 20, 12) / 1000;

const DAY = 86_400;
const GIB = 1024;

const SSD: DiskSpace = {
  total: 250 * GIB,
  used: 180 * GIB,
  free: 70 * GIB,
  kind: "ext4",
};

const HARD_DISK: DiskSpace = {
  total: 4000 * GIB,
  used: 900 * GIB,
  free: 3100 * GIB,
  kind: "ext4",
};

/** All recordings are on the first disk, because there is no other one. */
export function oneDisk(
  changes: Partial<SecondDiskStatus> = {},
): SecondDiskStatus {
  return {
    enabled: false,
    path: "",
    is_checked: true,
    problem: null,
    detail: null,
    is_usable: false,
    is_lost: false,
    is_full: false,
    are_both_full: false,
    first: {
      space: SSD,
      count: 60_000,
      size: 150 * GIB,
      oldest: TODAY - 7 * DAY,
      newest: TODAY,
    },
    second: null,
    due: { count: 0, size: 0 },
    run: null,
    last: null,
    next: null,
    ...changes,
  };
}

/** The older recordings are on the second one. */
export function twoDisks(
  changes: Partial<SecondDiskStatus> = {},
): SecondDiskStatus {
  return oneDisk({
    enabled: true,
    path: FOLDER,
    is_usable: true,
    second: {
      space: HARD_DISK,
      count: 300_000,
      size: 800 * GIB,
      oldest: TODAY - 37 * DAY,
      newest: TODAY - 7 * DAY,
    },
    ...changes,
  });
}

/** There are no recordings on the second one yet. */
export function emptyDisk(
  changes: Partial<SecondDiskStatus> = {},
): SecondDiskStatus {
  const nothing = { count: 0, size: 0, oldest: null, newest: null };
  return twoDisks({ second: { ...nothing, space: HARD_DISK }, ...changes });
}

/** Somebody has pulled the plug of the second one. */
export function lostDisk(
  changes: Partial<SecondDiskStatus> = {},
): SecondDiskStatus {
  const { second } = twoDisks();
  return twoDisks({
    problem: "missing",
    is_usable: false,
    is_lost: true,
    second: { ...second!, space: null },
    ...changes,
  });
}

type Settings = Record<string, unknown>;

/** Plays the part of the server that moves recordings. */
export class DiskServer {
  /** The disks that are there without being used. */
  found: FoundDisk[] = [{ path: FOLDER, space: HARD_DISK }];
  /** What's wrong with other folders. */
  readonly checks: Record<string, Partial<FolderCheck>> = {};
  /** What it was asked to do, like "look" or "check /media/second_disk". */
  readonly asked: string[] = [];
  /** The settings of the second disk that were saved. */
  readonly saved: Settings[] = [];
  /** Why it refuses to do anything. */
  refusal: string | null = null;
  /** What to do when settings are saved, or when it's asked to do something. */
  onChange: (what: string) => void = () => {};

  constructor(
    public status: SecondDiskStatus = oneDisk(),
    private readonly config: DeepPartial<typeof BASE_CONFIG> = {},
  ) {}

  async install(page: Page) {
    const { enabled, path } = this.status;
    let settings: Settings = { enabled, path, ...this.config.second_disk };

    await page.route("**/api/config", (route) =>
      route.fulfill({
        json: configFactory({ ...this.config, second_disk: settings }),
      }),
    );
    await page.route("**/api/config/raw_paths", (route) =>
      route.fulfill({ json: {} }),
    );
    await page.route("**/api/config/set", async (route) => {
      const { config_data } = route.request().postDataJSON();
      this.saved.push(config_data.second_disk);
      settings = { ...settings, ...config_data.second_disk };
      this.onChange("save");
      await route.fulfill({ json: { success: true } });
    });
    await page.route("**/api/second_disk", (route) =>
      route.fulfill({ json: this.status }),
    );
    await page.route("**/api/second_disk/disks", (route) =>
      route.fulfill({ json: this.found }),
    );
    await page.route("**/api/second_disk/check", async (route) => {
      const { path } = route.request().postDataJSON();
      this.asked.push(`check ${path}`);
      const nothing = { problem: null, detail: null, space: HARD_DISK };
      await route.fulfill({ json: { ...nothing, ...this.checks[path] } });
    });
    await page.route(
      /\/api\/second_disk\/(look|move|forget|take_over)$/,
      async (route) => {
        const what = route.request().url().split("/").pop()!;
        this.asked.push(what);

        if (this.refusal !== null) {
          const json = { success: false, message: this.refusal };
          await route.fulfill({ status: 409, json });
          return;
        }

        this.onChange(what);
        await route.fulfill({ json: { success: true, message: "" } });
      },
    );
  }
}
