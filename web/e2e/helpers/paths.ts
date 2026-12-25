/** The page that shows where everybody went in the picture of a camera. */
import type { Route } from "@playwright/test";
import type { FrigateApp } from "../fixtures/frigate-test";
import type { SavedObjectAnswer } from "../../src/lib/browser-detection/identify";
import { LINE_COLORS } from "../../src/lib/paths/draw";
import type { Kind } from "../../src/lib/paths/kinds";
import type { Place } from "../../src/lib/paths/way";
import { type ApiMockOverrides, PLACEHOLDER_PNG } from "./api-mocker";
import { RecordedWalk, WIDTH, walkerAt } from "./recording";

export const HOUR = 3600;

/** India, where a new hour starts when it's half past in most other countries. */
export const TIMEZONE = "Asia/Kolkata";

/** When March 10 starts there, in seconds since 1970. */
export const DAY = Date.UTC(2026, 2, 9, 18, 30) / 1000;

type Walk = {
  /** The hour of the day. */
  hour: number;
  from: Place;
  to: Place;
  label?: string;
  name?: string;
};

/** Somebody who goes straight from one place to another, within 20 seconds. */
export function walk(
  id: string,
  { hour, from, to, label = "person", name }: Walk,
): SavedObjectAnswer {
  const start_time = DAY + hour * HOUR;
  const at = (share: number, i: 0 | 1) => from[i] + (to[i] - from[i]) * share;

  return {
    ...{ id, label, name: name ?? null, start_time },
    ...{ found_by: null, unusual: null },
    end_time: start_time + 20,
    path: Array.from({ length: 11 }, (_, i) => [
      [at(i / 10, 0), at(i / 10, 1)],
      start_time + 2 * i,
    ]),
  };
}

/** Goes to the right, through the middle of the picture. */
export const SAM = walk("sam", {
  ...{ hour: 8, from: [0.1, 0.6], to: [0.9, 0.6] },
  name: "Sam",
});

/** What happened on that day, in no particular order. */
export const HOME = [
  SAM,
  walk("car", {
    ...{ hour: 18, from: [0.8, 0.1], to: [0.8, 0.9] },
    label: "car",
  }),
  walk("cat", {
    ...{ hour: 3, from: [0.2, 0.2], to: [0.4, 0.2] },
    label: "cat",
  }),
  // a stranger goes the other way
  walk("stranger", { hour: 17, from: [0.9, 0.7], to: [0.1, 0.7] }),
];

type Setup = Omit<ApiMockOverrides, "config"> & {
  objects?: SavedObjectAnswer[];
  /** The address of the page after its name, that day by default. */
  query?: string;
  config?: Record<string, unknown>;
  /** Whether the camera looks for objects at all. */
  isDetecting?: boolean;
  /** Holds back an answer, for the first request with 0. */
  wait?: (request: number) => Promise<void> | void;
};

export class PathsPage {
  /** What the server was asked for. */
  readonly requests: { camera: string; after: number; before: number }[] = [];
  /** How it answers. */
  status = 200;

  /** What's played, if that's the one who walks there. */
  readonly recording: RecordedWalk;

  constructor(
    private readonly app: FrigateApp,
    private readonly objects: SavedObjectAnswer[],
    private readonly wait: Setup["wait"],
  ) {
    this.recording = new RecordedWalk(app);
  }

  get page() {
    return this.app.page;
  }

  get picture() {
    return this.page.getByRole("img", { name: /^The paths? of / });
  }

  get list() {
    return this.page.getByRole("list", { name: "What it was" });
  }

  get rows() {
    return this.list.getByRole("button");
  }

  /** Something in the picture that can be moved. */
  handle(name: string) {
    return this.page.getByRole("slider", { name, exact: true });
  }

  /** The number at one side of the line, which shows only those. */
  side(direction: string) {
    return this.page.getByRole("button", {
      name: new RegExp(`^Show only the [\\d,]+ that went ${direction}$`),
    });
  }

  get chips() {
    return this.page
      .getByRole("group", { name: "Show only some objects" })
      .getByRole("button");
  }

  /** The bar for the time from an hour on, however long that is. */
  bar(hour: string) {
    return this.page
      .getByRole("group", { name: "When it was" })
      .getByRole("button", { name: new RegExp(`^${hour}:00 – `) });
  }

  async show(mode: "All" | "Line" | "Area") {
    await this.page
      .getByRole("radiogroup", { name: "What to show" })
      .getByRole("radio", { name: mode })
      .click();
  }

  async answer(route: Route) {
    const { pathname, searchParams } = new URL(route.request().url());
    const after = Number(searchParams.get("after"));
    const before = Number(searchParams.get("before"));
    const camera = pathname.split("/").at(-2)!;
    this.requests.push({ camera, after, before });
    await this.wait?.(this.requests.length - 1);
    await route.fulfill({
      status: this.status,
      json: this.objects.filter(
        ({ start_time, end_time }) =>
          start_time <= before && (end_time ?? Infinity) >= after,
      ),
    });
  }

  private async onScreen([x, y]: Place): Promise<[number, number]> {
    const box = (await this.picture.boundingBox())!;
    return [box.x + x * box.width, box.y + y * box.height];
  }

  /** Point at a place in the picture, or tap it on a phone. */
  async pointAt(place: Place) {
    const at = await this.onScreen(place);

    if (this.app.isMobile) {
      await this.page.touchscreen.tap(...at);
    } else {
      await this.page.mouse.move(...at);
    }
  }

  /** Drag something from one place in the picture to another. */
  async drag(from: Place, to: Place) {
    await this.page.mouse.move(...(await this.onScreen(from)));
    await this.page.mouse.down();
    await this.page.mouse.move(...(await this.onScreen(to)), { steps: 5 });
    await this.page.mouse.up();
  }

  /** What went through a place, by the color that's there, and how bright that is. */
  async paintAt([x, y]: Place): Promise<{ kind: Kind | null; light: number }> {
    const [red, green, blue, alpha] = await this.picture.evaluate(
      (picture, [x, y]) => {
        // the ways that count are right below what can be pointed at
        const canvases =
          picture.previousElementSibling!.querySelectorAll("canvas");
        const [top] = [...canvases]
          .reverse()
          .map(
            (canvas) =>
              canvas
                .getContext("2d")!
                .getImageData(x * canvas.width, y * canvas.height, 1, 1).data,
          )
          .filter(([, , , alpha]) => alpha > 0);
        return [...(top ?? [0, 0, 0, 0])];
      },
      [x, y],
    );
    const light = ((red + green + blue) / 3) * (alpha / 255);

    if (alpha === 0) {
      return { kind: null, light };
    }

    const distanceTo = (hex: string) =>
      Math.hypot(
        ...[red, green, blue].map(
          (value, i) => value - parseInt(hex.slice(1 + 2 * i, 3 + 2 * i), 16),
        ),
      );
    const [kind] = (Object.entries(LINE_COLORS) as [Kind, string][])
      .sort((a, b) => distanceTo(a[1]) - distanceTo(b[1]))
      .map(([kind]) => kind);
    return { kind, light };
  }

  /** What's in the address of the page. */
  get address() {
    return new URL(this.page.url()).searchParams;
  }

  get video() {
    return this.page.locator("video");
  }

  /** How far the marker on the recording is from the one who walks there. */
  async markerDistance(): Promise<number> {
    const second = await this.recording.second();
    const [x, y] = await this.page
      .locator("svg circle.stroke-white")
      .evaluate((marker) => {
        const { width, height } = marker.closest("svg")!.viewBox.baseVal;
        return [
          Number(marker.getAttribute("cx")) / width,
          Number(marker.getAttribute("cy")) / height,
        ];
      });
    // it's where they stand
    return Math.hypot(x - walkerAt(second) - WIDTH / 2, y - 0.9);
  }
}

/** Open the page for one day of the front door. */
export async function openPaths(
  app: FrigateApp,
  {
    objects = HOME,
    query = `days=${DAY}-${DAY + 24 * HOUR}`,
    config,
    isDetecting = true,
    wait,
    ...overrides
  }: Setup = {},
): Promise<PathsPage> {
  const paths = new PathsPage(app, objects, wait);
  await app.installDefaults({
    ...overrides,
    config: {
      ui: { timezone: TIMEZONE, time_format: "24hour" },
      cameras: {
        front_door: {
          detect: { enabled: isDetecting },
          record: { enabled: true, sub: { enabled: true } },
        },
      },
      ...config,
    },
  });
  await app.page.route("**/latest.webp**", (route) =>
    route.fulfill({ contentType: "image/png", body: PLACEHOLDER_PNG }),
  );
  await paths.recording.install(app);
  await app.page.route("**/api/*/objects**", (route) => paths.answer(route));
  await app.goto(`/paths?camera=front_door&${query}`);
  return paths;
}
