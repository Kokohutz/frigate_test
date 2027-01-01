/** The recording of two people, with the list of what's known about them beside it. */
import type { Page } from "@playwright/test";
import type { FrigateApp } from "../fixtures/frigate-test";
import type { UserProfile } from "../fixtures/mock-data/profile";
import { RecordedWalk, START } from "./recording";

/** The one who walks. */
export const WALKER = "1700000000.5-walker";

type Details = {
  profile?: UserProfile;
  /** What happened to the walker, by the second of the clip. */
  timeline?: { second: number; class_type: string; box: number[] }[];
  /** More that the server knows. */
  mock?: (page: Page) => Promise<void>;
};

export async function openDetails(
  app: FrigateApp,
  { profile, timeline = [], mock }: Details = {},
): Promise<RecordedWalk> {
  const { page } = app;
  const times = { start_time: START, end_time: START + 40 };
  await app.installDefaults({
    reviews: [
      {
        ...{ id: "walk", camera: "front_door", severity: "alert", ...times },
        ...{ has_been_reviewed: false, thumb_path: "/clips/walk.webp" },
        data: {
          ...{ audio: [], detections: [WALKER], objects: ["person"] },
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
  await page.route("**/api/timeline**", (route) =>
    route.fulfill({
      json: timeline.map(({ second, class_type, box }) => ({
        ...{ camera: "front_door", source: "tracked_object" },
        ...{ source_id: WALKER, timestamp: START + second, class_type },
        data: {
          ...{ camera: "front_door", label: "person", sub_label: null },
          ...{ score: 0.8, box, region: [0, 0, 1, 1] },
          ...{ attribute: "", zones: [] },
        },
      })),
    }),
  );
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
