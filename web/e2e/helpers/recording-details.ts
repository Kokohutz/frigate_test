/** The recording of two people, with the list of what's known about them beside it. */
import type { Page } from "@playwright/test";
import type { FrigateApp } from "../fixtures/frigate-test";
import type { UserProfile } from "../fixtures/mock-data/profile";
import { RecordedWalk, START } from "./recording";

/** The one who walks. */
export const WALKER = "1700000000.5-walker";

/** What could be heard, by the seconds of the clip. */
export type HeardSound = {
  label: string;
  /** When it began and was over. Without that, there's no event of it. */
  during?: [number, number];
};

type Details = {
  profile?: UserProfile;
  /** What happened to the walker, by the second of the clip. */
  timeline?: { second: number; class_type: string; box: number[] }[];
  sounds?: HeardSound[];
  /** Whether the walker has anything to do with it. */
  isSeen?: boolean;
  /** Whether it still goes on. */
  isOngoing?: boolean;
  /** More that the server knows. */
  mock?: (page: Page) => Promise<void>;
};

/** The events of sounds, as the server knows them right now. */
const getSoundEvents = (sounds: HeardSound[]) =>
  sounds.flatMap(({ label, during }, i) =>
    during
      ? [
          {
            ...{ id: `sound-${i}`, label, sub_label: null, zones: [] },
            ...{ camera: "front_door", has_clip: true, has_snapshot: true },
            start_time: START + during[0],
            end_time: START + during[1],
            data: { type: "audio", score: 0.9, top_score: 0.9 },
          },
        ]
      : [],
  );

export async function openDetails(
  app: FrigateApp,
  {
    profile,
    timeline = [],
    sounds = [],
    isSeen = true,
    isOngoing = false,
    mock,
  }: Details = {},
): Promise<RecordedWalk> {
  const { page } = app;
  const times = { start_time: START, end_time: START + 40 };
  await app.installDefaults({
    reviews: [
      {
        ...{ id: "walk", camera: "front_door", severity: "alert", ...times },
        ...(isOngoing && { end_time: null }),
        ...{ has_been_reviewed: false, thumb_path: "/clips/walk.webp" },
        data: {
          audio: [...new Set(sounds.map(({ label }) => label))],
          ...(isSeen
            ? { detections: [WALKER], objects: ["person"] }
            : { detections: [], objects: [] }),
          ...{ sub_labels: [], significant_motion_areas: [], zones: [] },
        },
      },
    ] as never,
    config: { cameras: { front_door: { record: { enabled: true } } } },
    profile,
  });
  await mock?.(page);
  const walk = new RecordedWalk(app);
  await walk.install(app);
  await page.route("**/api/event_ids**", (route) =>
    route.fulfill({
      json: [
        {
          ...{ id: WALKER, label: "person", sub_label: null },
          ...{ camera: "front_door", zones: [], ...times },
          ...{ has_clip: true, has_snapshot: true },
          data: {
            ...{ type: "object", score: 0.8, top_score: 0.8 },
            ...{ path_data: [], box: [0.1, 0.2, 0.1, 0.4] },
          },
        },
      ],
    }),
  );
  await page.route("**/api/events?**", (route) => {
    const { searchParams } = new URL(route.request().url());
    const labels = searchParams.get("labels")?.split(",") ?? [];
    const after = Number(searchParams.get("after"));
    const before = Number(searchParams.get("before") ?? Infinity);
    return route.fulfill({
      json: getSoundEvents(sounds).filter(
        (event) =>
          searchParams.get("cameras") === event.camera &&
          labels.includes(event.label) &&
          event.start_time > after &&
          event.start_time < before,
      ),
    });
  });
  await page.route("**/api/timeline**", (route) => {
    const id = new URL(route.request().url()).searchParams.get("source_id");
    const sound = getSoundEvents(sounds).find((event) => event.id === id);

    if (sound) {
      const { label, start_time: timestamp } = sound;
      return route.fulfill({
        json: [
          {
            ...{ camera: "front_door", source: "audio", source_id: id },
            ...{ timestamp, class_type: "heard" },
            data: { label, sub_label: null },
          },
        ],
      });
    }

    return route.fulfill({
      json: timeline.map(({ second, class_type, box }) => ({
        ...{ camera: "front_door", source: "tracked_object" },
        ...{ source_id: WALKER, timestamp: START + second, class_type },
        data: {
          ...{ camera: "front_door", label: "person", sub_label: null },
          ...{ score: 0.8, box, region: [0, 0, 1, 1] },
          ...{ attribute: "", zones: [] },
        },
      })),
    });
  });
  await app.goto("/review");
  await page.locator(".review-item").first().click();

  if (app.isMobile) {
    await page.getByRole("button", { name: /select timeline/i }).click();
    await page.getByText("Detail", { exact: true }).click();
  } else {
    await page.getByRole("radio", { name: "Detail" }).click();
  }

  return walk;
}
