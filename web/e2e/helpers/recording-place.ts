/** A server that saves footage in the folder that somebody chooses. */
import type { Page } from "@playwright/test";
import type {
  RecordingPlace,
  RecordingPlaces,
} from "../../src/types/recordingPlace";
import type { FolderCheck } from "../../src/types/secondDisk";

const GIB = 1024;
const TODAY = Date.UTC(2026, 6, 20, 12) / 1000;
const DAY = 86_400;

export const STANDARD = "/media/frigate";
export const BIG = "/media/disk2";

export function place(
  path: string,
  changes: Partial<RecordingPlace> = {},
): RecordingPlace {
  return {
    path,
    is_away: false,
    space: {
      total: 250 * GIB,
      used: 180 * GIB,
      free: 70 * GIB,
      kind: "ext4",
    },
    count: 60_000,
    size: 150 * GIB,
    oldest: TODAY - 7 * DAY,
    newest: TODAY,
    ...changes,
  };
}

const BIG_SPACE = {
  total: 4000 * GIB,
  used: 900 * GIB,
  free: 3100 * GIB,
  kind: "ext4",
};

/** Nobody has chosen anything. */
export function standardPlace(
  changes: Partial<RecordingPlaces> = {},
): RecordingPlaces {
  return {
    path: STANDARD,
    standard_path: STANDARD,
    chosen: STANDARD,
    needs_restart: false,
    problem: null,
    detail: null,
    places: [place(STANDARD)],
    disks: [],
    ...changes,
  };
}

/** Footage goes to the big disk, and there's still some in the standard folder. */
export function bigPlace(
  changes: Partial<RecordingPlaces> = {},
): RecordingPlaces {
  return standardPlace({
    path: BIG,
    chosen: BIG,
    places: [place(BIG, { space: BIG_SPACE }), place(STANDARD)],
    disks: [{ path: BIG, space: BIG_SPACE }],
    ...changes,
  });
}

/** Plays the part of the server. */
export class PlaceServer {
  /** What's wrong with other folders. */
  readonly checks: Record<string, Partial<FolderCheck>> = {};
  /** The folders that were saved. */
  readonly saved: string[] = [];
  /** Why it refuses to save. */
  refusal: string | null = null;

  constructor(
    public status: RecordingPlaces = standardPlace({
      disks: [{ path: BIG, space: BIG_SPACE }],
    }),
  ) {}

  async install(page: Page) {
    await page.route("**/api/recordings/storage", (route) =>
      route.fulfill({ json: {} }),
    );
    await page.route("**/api/recording_place", (route) =>
      route.fulfill({ json: this.status }),
    );
    await page.route("**/api/recording_place/check", async (route) => {
      const { path } = route.request().postDataJSON();
      const good = { problem: null, detail: null, space: BIG_SPACE };
      await route.fulfill({ json: { ...good, ...this.checks[path] } });
    });
    await page.route("**/api/config/set", async (route) => {
      if (this.refusal) {
        const json = { success: false, message: this.refusal };
        await route.fulfill({ status: 400, json });
        return;
      }

      const { path } = route.request().postDataJSON().config_data.record;
      this.saved.push(path);
      const chosen = path || STANDARD;
      const needs_restart = chosen !== this.status.path;
      this.status = { ...this.status, chosen, needs_restart };
      await route.fulfill({ json: { success: true } });
    });
  }
}
