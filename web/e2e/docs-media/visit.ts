/** Opens the web app the way the people in the made-up home see it. */
import type { Page, WebSocketRoute } from "@playwright/test";
import type { FrigateApp } from "../fixtures/frigate-test";
import {
  type CameraActivityState,
  defaultCameraActivity,
} from "../fixtures/mock-data/camera-activity";
import { FakeHub, installDetector } from "../helpers/device-detection";
import { LivePicture, WORKER } from "../helpers/live-picture";
import { CONFIG_SCHEMA } from "../helpers/second-disk";
import {
  installPictures,
  type MomentName,
  MOMENTS,
  type Now,
  NOW,
  pictureOf,
  quietNow,
} from "./day";
import type { Studio } from "./film";
import type { CameraName } from "./home";
import { installServer, STATS } from "./server";

const HOUR = 3600;

/** Where everybody went today in front of the house. */
export const PATHS = `/paths?camera=front_door&days=${NOW - 14 * HOUR}-${NOW + 10 * HOUR}`;

/** Across the gate, from the left to the right. */
export const GATE = [
  [0.39, 0.43],
  [0.61, 0.43],
] as const;

/** What the cameras send, picture by picture. */
export class LiveVideo {
  private readonly viewers = new Map<string, WebSocketRoute[]>();

  async install(page: Page) {
    await page.routeWebSocket("**/live/**", (socket) => {
      const camera = new URL(socket.url()).pathname.split("/").pop()!;
      const viewers = this.viewers.get(camera) ?? [];
      viewers.push(socket);
      this.viewers.set(camera, viewers);
      socket.onClose(() => {
        viewers.splice(viewers.indexOf(socket), 1);
      });
    });
  }

  isWatched(camera: CameraName) {
    return Boolean(this.viewers.get(camera)?.length);
  }

  send(camera: CameraName, picture: Buffer) {
    for (const viewer of this.viewers.get(camera) ?? []) {
      viewer.send(picture);
    }
  }

  /** Show this picture until the page is closed. */
  keepSending(page: Page, camera: CameraName, picture: Buffer) {
    const timer = setInterval(() => this.send(camera, picture), 50);
    page.once("close", () => clearInterval(timer));
  }
}

type Setup = {
  /** What the cameras show, unless nothing happens there. */
  now?: () => Now;
  video?: LiveVideo;
  /** The script that plays the detector of this device. */
  detector?: string;
  /** Further ones, as in config.yml. */
  settings?: object;
  /** Further mocks, which go before the others. */
  mock?: (page: Page) => Promise<unknown>;
};

/** Get everything ready that the web app asks for. */
export async function installHome(
  app: FrigateApp,
  {
    now,
    video = new LiveVideo(),
    detector = WORKER,
    settings,
    mock,
  }: Setup = {},
) {
  const { page } = app;
  const quiet = quietNow();
  await app.installDefaults({ configSchema: CONFIG_SCHEMA, stats: STATS });
  await installServer(page, settings);
  await installPictures(page, now ?? (() => quiet));
  await video.install(page);
  await new FakeHub().install(page);
  await installDetector(page, detector);
  await mock?.(page);
}

export async function visit(app: FrigateApp, path: string, setup?: Setup) {
  await app.page.clock.setFixedTime(NOW * 1000);
  await installHome(app, setup);
  await app.goto(path);
}

/** What the cameras show while this happens. */
export function nowWith(name: MomentName): Now {
  const { camera } = MOMENTS[name];
  return { ...quietNow(), [camera]: String(pictureOf(name).shot) };
}

/**
 * Let the server see something, next to the car that's always at the garage.
 *
 * @param seen Since when each of it is there. The last one is new.
 */
export function tellAbout(
  app: FrigateApp,
  seen: Partial<Record<MomentName, number>>,
) {
  const all = Object.entries(seen).map(([name, start_time]) => {
    const { camera, label, severity } = MOMENTS[name as MomentName];
    return {
      ...{ id: name, camera, label, severity, start_time },
      ...{ score: 0.94, sub_label: null, stationary: false },
    };
  });
  const car = {
    ...{ ...all[0], id: "car", camera: "garage", label: "car" },
    ...{ severity: undefined, stationary: true, start_time: NOW - HOUR },
  };
  const activity: Record<string, CameraActivityState> = {};

  for (const camera of ["front_door", "garage", "backyard"]) {
    const isHere = (object: { camera: string }) => object.camera === camera;
    activity[camera] = {
      ...defaultCameraActivity(),
      motion: all.some(isHere),
      objects: [...all, car].filter(isHere) as never[],
    };
  }

  app.ws.sendCameraActivity(activity);
  const { severity, ...newest } = all.at(-1)!;
  const news = { ...newest, max_severity: severity };
  app.ws.sendEvent({ type: "new", before: news, after: news });
}

/**
 * Open a page that plays the video of a camera while something happens there.
 * @param before What to wait for before it happens
 */
export async function watch(
  app: FrigateApp,
  path: string,
  name: MomentName,
  studio: Studio,
  before = () => app.page.locator("#pageRoot").waitFor(),
) {
  const { page } = app;
  const { shot, box } = pictureOf(name);
  const video = new LiveVideo();
  const picture = await studio.live(String(shot));
  await visit(app, path, { video, now: () => nowWith(name) });
  video.keepSending(page, MOMENTS[name].camera, picture);
  await before();
  tellAbout(app, { [name]: NOW - 5 });
  await page
    .getByTestId("live-object-boxes")
    .waitFor({ state: "attached", timeout: 15_000 });
  await new LivePicture(page).show({ box, score: 0.94 });
}
