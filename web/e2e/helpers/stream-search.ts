/**
 * A stand-in for the search for streams in the wizard. The real one, in
 * frigate/camera_finder/streams.py, has tests of its own with pretend cameras.
 */
import { expect, type Locator, type Page } from "@playwright/test";
import type {
  CameraBrand,
  FoundStream,
  OnvifProbeResponse,
  StreamSearch,
} from "../../src/types/cameraWizard";

export const HOST = "192.168.1.100";
export const MAIN: FoundStream = {
  url: `rtsp://admin:pw@${HOST}:554/stream1`,
  width: 3840,
  height: 2160,
  fps: 15,
  video: "h264",
  audio: "aac",
};
export const SUB: FoundStream = {
  url: `rtsp://admin:pw@${HOST}:554/stream2`,
  width: 1280,
  height: 720,
  fps: 15,
  video: "h264",
  audio: null,
};

type Outcome = {
  streams?: FoundStream[];
  camera?: Partial<OnvifProbeResponse>;
  make?: CameraBrand;
  trouble?: StreamSearch["trouble"];
};

/** Let the search end like this. Several are for one search each, the last one stays. */
export async function mockStreamSearch(page: Page, ...outcomes: Outcome[]) {
  const asked: Record<string, string>[] = [];
  await page.route("**/api/cameras/streams", (route) => {
    asked.push(route.request().postDataJSON());
    const {
      streams = [],
      camera,
      make = null,
      trouble = null,
    } = outcomes.length > 1 ? outcomes.shift()! : outcomes[0];
    const lines = [
      { step: "knock" },
      { step: "onvif" },
      ...(camera ? [{ camera: { success: true, ...camera } }] : []),
      { make },
      { step: "measure" },
      ...streams.map((stream) => ({ stream })),
      {
        done: trouble
          ? { trouble }
          : {
              record: streams[0].url,
              detect: streams.at(-1)!.url,
              trouble,
            },
      },
    ];
    return route.fulfill({
      contentType: "application/x-ndjson",
      body: lines.map((line) => JSON.stringify(line) + "\n").join(""),
    });
  });
  await page.route("**/api/ffprobe/snapshot**", (route) =>
    route.fulfill({
      contentType: "image/svg+xml",
      body: '<svg xmlns="http://www.w3.org/2000/svg" width="1280" height="720"><rect width="1280" height="720" fill="#456"/></svg>',
    }),
  );
  return asked;
}

/** Open the wizard and fill in its first step. */
export async function startWizard(
  page: Page,
  name = "test_camera",
  address = HOST,
): Promise<Locator> {
  await page.getByRole("button", { name: /Add New Camera/i }).click();
  const dialog = page.getByRole("dialog");
  await expect(dialog).toBeVisible();
  await dialog.getByPlaceholder(/front_door/i).fill(name);
  await dialog.getByPlaceholder(HOST).fill(address);
  await dialog.getByRole("button", { name: /^Continue$/i }).click();
  return dialog;
}

/** Go on from what the search has found to the roles of the streams. */
export async function goToStreams(dialog: Locator) {
  await expect(
    dialog.getByRole("list", { name: "Streams that work" }),
  ).toBeVisible();
  await dialog.getByRole("button", { name: /^Continue$/i }).click();
  await expect(
    dialog.getByRole("button", { name: /Add Another Stream/i }),
  ).toBeVisible();
}
