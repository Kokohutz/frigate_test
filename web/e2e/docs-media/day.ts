/** A day in the made-up home, the way the web app of its Frigate gets to know about it. */
import type { Page } from "@playwright/test";
import type { SavedObjectAnswer } from "../../src/lib/browser-detection/identify";
import { AUTOMATIC_CLIPS, type Export } from "../../src/types/export";
import type { MessageRule, SentMessage } from "../../src/types/messages";
import type { ReviewSegment } from "../../src/types/review";
import {
  delivery,
  MessageServer,
  NOW,
  sent,
  TELEGRAM,
  TIMEZONE,
} from "../helpers/messages";
import { FOLDER } from "../helpers/second-disk";
import { DAYS } from "../helpers/unusual";
import type { Box, Person } from "./draw";
import { dice } from "./draw";
import { around, type CameraName, shoot, type Shot, type Time } from "./home";

export { NOW, TIMEZONE };

const MINUTE = 60;
const HOUR = 60 * MINUTE;

/* ---------- who lives there, and who comes by ---------- */

type Look = Omit<Person, "at">;

export const SAM: Look = {
  shirt: "#e0b84c",
  trousers: "#38455c",
  hair: "#6b4226",
};
export const MIA: Look = {
  shirt: "#7a6fd1",
  trousers: "#e6dfd0",
  hair: "#b9793f",
  skin: "#e8b998",
  height: 1.66,
};
export const ALEX: Look = {
  shirt: "#c8553d",
  trousers: "#58708a",
  hair: "#a9793f",
  height: 1.35,
};
export const COURIER: Look = {
  shirt: "#8b5a2b",
  trousers: "#4a3a2c",
  hair: "#2b2320",
  carries: "parcel",
};
const STRANGER: Look = {
  shirt: "#b7bfcc",
  trousers: "#6d7684",
  hair: "#2a2d33",
  carries: "bag",
};

type Moment = {
  camera: CameraName;
  time: Time;
  label: "person" | "car" | "dog" | "cat";
  name?: string;
  /** How many seconds before now. */
  ago: number;
  severity: "alert" | "detection";
  /** What the camera sees then, or some seconds later. Returns where it is. */
  enter: (shot: Shot, later: number) => Box;
};

/** Which part of a step somebody is in who has walked for so many seconds. */
export const stepAt = (seconds: number) => (seconds * 0.95) % 1;

export const MOMENTS = {
  courier: {
    ...{ camera: "front_door", time: "day", label: "person" },
    ...{ ago: 4 * MINUTE, severity: "alert" },
    enter: (shot, later) =>
      shot.person({
        ...{ ...COURIER, at: [0.7, 6.2 - 1.1 * later], facing: 0 },
        step: stepAt(later + 0.2),
      }),
  },
  garden: {
    ...{ camera: "backyard", time: "day", label: "person", name: "Alex" },
    ...{ ago: 16 * MINUTE, severity: "alert" },
    enter: (shot, later) => {
      const step = stepAt(1.4 * later + 0.2);
      shot.animal({ at: [-0.6 + 1.3 * later, 8.4], facing: 1, step });
      const at: Person["at"] = [1.6 + 1.3 * later, 7.6];
      return shot.person({ ...ALEX, at, facing: 1, step });
    },
  },
  mia: {
    ...{ camera: "garage", time: "day", label: "person", name: "Mia" },
    ...{ ago: 35 * MINUTE, severity: "alert" },
    enter: (shot, later) => {
      shot.car({ at: [-0.9, 7.2], along: "y" });
      const at: Person["at"] = [2.6 + 1.1 * later, 6.6];
      const step = stepAt(later + 0.15);
      return shot.person({ ...MIA, at, facing: 1, step });
    },
  },
  arrival: {
    ...{ camera: "garage", time: "day", label: "car" },
    ...{ ago: 36 * MINUTE, severity: "alert" },
    enter: (shot, later) => {
      const left = Math.max(0, 1 - later / 2.5);
      return shot.car({ at: [-0.9, 7.2 - 1.6 * left ** 2], along: "y" });
    },
  },
  dog: {
    ...{ camera: "backyard", time: "day", label: "dog" },
    ...{ ago: 3.2 * HOUR, severity: "detection" },
    enter: (shot) => shot.animal({ at: [0.8, 8], facing: -1, step: 0.2 }),
  },
  sam: {
    ...{ camera: "front_door", time: "day", label: "person", name: "Sam" },
    ...{ ago: 5.9 * HOUR, severity: "alert" },
    enter: (shot) =>
      shot.person({ ...SAM, at: [0.5, 7.4], step: 0.7, isGoing: true }),
  },
  cat: {
    ...{ camera: "backyard", time: "night", label: "cat" },
    ...{ ago: 8.6 * HOUR, severity: "detection" },
    enter: (shot) =>
      shot.animal({
        ...{ at: [-1.2, 7.4], facing: 1, step: 0.2 },
        ...{ color: "#c9c4bb", isCat: true },
      }),
  },
  stranger: {
    ...{ camera: "front_door", time: "night", label: "person" },
    ...{ ago: 10.8 * HOUR, severity: "alert" },
    enter: (shot) =>
      shot.person({ ...STRANGER, at: [-1.9, 6.3], facing: 1, step: 0.3 }),
  },
  evening: {
    ...{ camera: "garage", time: "evening", label: "person", name: "Sam" },
    ...{ ago: 16.8 * HOUR, severity: "alert" },
    enter: (shot) => {
      shot.car({ at: [-0.9, 7.2], along: "y" });
      return shot.person({ ...SAM, at: [3.4, 6.4], facing: -1, step: 0.15 });
    },
  },
} satisfies Record<string, Moment>;

export type MomentName = keyof typeof MOMENTS;

type Picture = { shot: Shot; box: Box };

/** The picture of a moment or of some seconds later, and where in it to look. */
export function pictureOf(name: MomentName, later = 0): Picture {
  const { camera, time, enter }: Moment = MOMENTS[name];
  const shot = shoot(camera, time);
  return { shot, box: enter(shot, later) };
}

/* ---------- what the server says about it ---------- */

export function timeOf(name: MomentName): number {
  return NOW - MOMENTS[name].ago;
}

/** The items of the review page. */
export function reviewItems(names: MomentName[]): ReviewSegment[] {
  return names.map((name) => {
    const { camera, label, severity, name: person }: Moment = MOMENTS[name];
    const start_time = timeOf(name);
    const unusual =
      name === "stranger"
        ? [
            {
              ...{ id: name, label, reason: "time", time: start_time },
              ...{ days: DAYS, seen: 0 },
            },
          ]
        : [];

    return {
      ...{ id: `review-${name}`, camera, severity, start_time },
      end_time: start_time + 24,
      thumb_path: `/clips/review/${name}.webp`,
      has_been_reviewed: false,
      data: {
        ...{ audio: [], detections: [name], significant_motion_areas: [] },
        objects: person ? [`${label}-verified`] : [label],
        ...{ sub_labels: person ? [person] : [], zones: [], unusual },
      },
    } as ReviewSegment;
  });
}

/** What was found, as the list of objects has it. */
export function savedObjects(names: MomentName[]) {
  return names.map((name) => {
    const { camera, label, name: person }: Moment = MOMENTS[name];
    const start_time = timeOf(name);
    return {
      ...{ id: name, camera, label, sub_label: person ?? null, start_time },
      ...{ end_time: start_time + 24, has_clip: true, has_snapshot: true },
      ...{ zones: [], retain_indefinitely: false, plus_id: null },
      data: { box: pictureOf(name).box, score: 0.94, top_score: 0.96 },
    };
  });
}

const titleOf = (name: string) =>
  name.replace(/_/g, " ").replace(/\b\w/g, (letter) => letter.toUpperCase());

/** The clips that a rule for everybody and everything has saved. */
export function savedClips(names: MomentName[]): Export[] {
  const format = new Intl.DateTimeFormat("en-US", {
    ...{ timeZone: TIMEZONE, month: "short", day: "numeric" },
    ...{ hour: "2-digit", minute: "2-digit", hourCycle: "h23" },
  });

  return names.map((name) => {
    const { camera, label, name: person }: Moment = MOMENTS[name];
    const who = person ?? titleOf(label);
    const where = titleOf(camera);
    const when = format.format(timeOf(name) * 1000).replace(",", "");
    return {
      ...{ id: name, camera, name: `${who} at ${where}, ${when}` },
      ...{ date: timeOf(name) - 5, in_progress: false },
      video_path: `/media/frigate/exports/${name}.mp4`,
      thumb_path: `/media/frigate/clips/export/${name}.webp`,
      export_case_id: AUTOMATIC_CLIPS,
    };
  });
}

/** What the rules of this home told its people. */
const TOLD: [MomentName, string, string][] = [
  ["courier", "At the door", "Person on camera Front Door at 13:56"],
  ["mia", "Mia is home", "Mia on camera Garage at 13:25"],
  ["stranger", "Unusual visitors", "Person on camera Front Door at 03:12"],
  ["evening", "Sam is home", "Sam on camera Garage at 21:12"],
];

function messages(): SentMessage[] {
  return TOLD.map(([name, title, text]) => {
    const { camera } = MOMENTS[name];
    const time = timeOf(name);
    return sent({
      ...{ id: name, title, text, time, camera },
      picture: `/clips/messages/${camera}/${name}.jpg`,
      page: `/moment?camera=${camera}&time=${time}&id=${name}`,
      deliveries: [
        delivery("telegram", { since: time, tried: time }),
        ...(name === "stranger"
          ? [delivery("push", { since: time, tried: time })]
          : []),
      ],
    });
  });
}

const RULES: Partial<MessageRule>[] = [
  {
    ...{ name: "At the door", objects: ["person"], cameras: ["front_door"] },
    ...{ zones: ["walkway"], channels: ["telegram"] },
  },
  {
    ...{ name: "Unusual visitors", objects: ["person"], only_unusual: true },
    ...{ channels: ["telegram", "push"], pause: 1 },
  },
  {
    ...{ name: "Alex isn't home by three", nobody: true, names: ["Alex"] },
    ...{ start: "13:00", end: "15:00", channels: ["push"] },
    days: ["monday", "tuesday", "wednesday", "thursday", "friday"],
  },
  {
    ...{ name: "A car stops at the garage", objects: ["car"], stays: 60 },
    ...{ cameras: ["garage"], channels: ["telegram"] },
  },
];

/** The server of this home, as far as its messages and settings go. */
/** @param settings Further ones, as in config.yml */
export function madeUpServer(settings = {}): MessageServer {
  const watching = {
    detect: { enabled: true },
    record: { enabled: true, enabled_in_config: true },
    objects: { track: ["person", "car", "dog", "cat"] },
  };
  const server = new MessageServer(
    {
      ...{ rules: RULES, channels: TELEGRAM, timezone: TIMEZONE },
      address: "https://home.example",
    },
    {
      ...settings,
      ui: { timezone: TIMEZONE },
      notifications: { enabled: true, email: "someone@home.example" },
      second_disk: { enabled: true, path: FOLDER, after_days: 7 },
      cameras: {
        front_door: { ...watching, friendly_name: "Front Door" },
        garage: { ...watching, friendly_name: "Garage", ui: { order: 1 } },
        backyard: { ...watching, friendly_name: "Backyard", ui: { order: 2 } },
      },
    } as never,
  );
  server.devices.add("a phone").add("a laptop");
  server.channels.telegram = { last_sent: timeOf("courier") };
  server.channels.push = { last_sent: timeOf("stranger") };
  server.status = { messages: messages() };
  return server;
}

/* ---------- the ways of a day in front of the house ---------- */

type Way = [x: number, y: number][];

const FRONT = shoot("front_door");

/** Nobody turns on the spot, so go around the corners (a Catmull-Rom spline). */
function smooth(corners: Way, parts = 5): Way {
  const at = (i: number) =>
    corners[Math.max(0, Math.min(corners.length - 1, i))];
  const way = corners.slice(1).flatMap((_, i) =>
    Array.from({ length: parts }, (_, part) => {
      const share = part / parts;
      const [a, b, c, d] = [at(i - 1), at(i), at(i + 1), at(i + 2)];
      return [0, 1].map(
        (axis) =>
          b[axis] +
          (share / 2) *
            (c[axis] -
              a[axis] +
              share *
                (2 * a[axis] -
                  5 * b[axis] +
                  4 * c[axis] -
                  d[axis] +
                  share * (3 * (b[axis] - c[axis]) + d[axis] - a[axis]))),
      ) as Way[number];
    }),
  );
  return [...way, corners.at(-1)!];
}

/** Somebody who goes along a way, a little crooked like everybody. */
function goes(
  id: string,
  { label = "person", name = null }: { label?: string; name?: string | null },
  start_time: number,
  speed: number,
  way: Way,
  next: () => number,
): SavedObjectAnswer {
  const path: SavedObjectAnswer["path"] = [];
  const [amount, phase] = [label === "car" ? 0.12 : 0.22, next() * 6];
  let time = start_time;

  way.slice(1).forEach((to, i) => {
    const from = way[i];
    const length = Math.hypot(to[0] - from[0], to[1] - from[1]);
    const count = Math.max(2, Math.round(length / speed / 0.6));

    for (let step = i ? 1 : 0; step <= count; step++) {
      const share = step / count;
      const off = Math.sin(phase + time * 0.7) * amount;
      const at: [number, number] = [
        from[0] + (to[0] - from[0]) * share + off * 0.6,
        from[1] + (to[1] - from[1]) * share + off,
      ];
      const [x, y] = FRONT.footOf(at);

      if (x > 0.005 && x < 0.995 && y < 0.995) {
        path.push([[x, y], time]);
      }

      time += length / speed / count;
    }
  });

  return {
    ...{ id, label, name, start_time, end_time: time, path },
    ...{ found_by: null, unusual: null },
  };
}

/** Everybody and everything that moved in front of the house since midnight. */
export function walks(): SavedObjectAnswer[] {
  const next = dice(2026);
  const midnight = NOW - 14 * HOUR;
  const all: SavedObjectAnswer[] = [];
  const at = (hour: number) => midnight + hour * HOUR;
  const some = (from: number, to: number) => from + (to - from) * next();
  // most are on their way in the morning and around noon
  const busy = () =>
    at(
      next() < 0.55
        ? some(6.6, 9.3)
        : next() < 0.5
          ? some(11, 13.9)
          : some(9, 13),
    );

  for (let i = 0; i < 14; i++) {
    const [y, side] = [some(12.5, 13.7), next() < 0.5 ? 1 : -1];
    const way: Way = [
      [-17 * side, y],
      [0, y + some(-0.2, 0.2)],
      [17 * side, y],
    ];
    all.push(goes(`walker-${i}`, {}, busy(), some(1.1, 1.6), way, next));
  }

  for (let i = 0; i < 17; i++) {
    const side = next() < 0.5 ? 1 : -1;
    const y = side > 0 ? some(15.7, 16.3) : some(19, 19.6);
    const way: Way = [
      [-26 * side, y],
      [26 * side, y],
    ];
    all.push(
      goes(`car-${i}`, { label: "car" }, busy(), some(7, 11), way, next),
    );
  }

  const door: Way = [
    [0.6, 12.8],
    [0.6, 11.4],
    [0.7, 7],
    [0.6, 2.1],
  ];
  const visits: [number, string | null, boolean][] = [
    [7.4, "Mia", false],
    [8.1, "Sam", false],
    [7.8, "Alex", false],
    [9.7, null, true],
    [9.8, null, false],
    [11.2, null, true],
    [11.3, null, false],
    [13.2, "Alex", true],
    [13.93, null, true],
    [13.96, null, false],
  ];
  visits.forEach(([hour, name, isComing], i) => {
    const way: Way = door.map(([x, y]) => [x + some(-0.45, 0.45), y]);
    const from: Way = isComing ? way : [...way].reverse();
    all.push(goes(`visit-${i}`, { name }, at(hour), 1.2, from, next));
  });

  all.push(
    goes(
      "short-cut",
      { name: "Alex" },
      at(13.4),
      1.6,
      smooth([
        [0.4, 2.6],
        [-2.6, 5.2],
        [-4.2, 7.6],
        [-3, 10],
        [-0.2, 11.6],
        [2, 12.9],
      ]),
      next,
    ),
    goes(
      "neighbors-cat",
      { label: "cat" },
      at(5.2),
      1,
      smooth([
        [-9, 9.6],
        [-4, 7.6],
        [1, 6.4],
        [4.6, 7.6],
        [8.6, 8.4],
      ]),
      next,
    ),
  );
  return all;
}

/** The picture of somebody who went along one of these ways, half way. */
function walkerPicture({ id, label, name, path }: SavedObjectAnswer): Picture {
  const next = dice([...id].reduce((sum, c) => sum * 31 + c.charCodeAt(0), 7));
  const pick = <T>(choices: T[]) =>
    choices[Math.floor(next() * choices.length)];
  const [[x, y]] = path[Math.floor(path.length / 2)];
  const [endX] = path.at(-1)![0];
  const facing = endX > x ? 1 : -1;
  const at = FRONT.placeOf([x, y]);
  const shot = shoot("front_door");
  const step = next();

  if (label === "car") {
    const color = pick(["#5b6f86", "#b9bec4", "#a4483c", "#4f6b52", "#d8d3c6"]);
    return {
      shot,
      box: shot.car({ at, along: "x", color, isReversed: facing < 0 }),
    };
  }

  if (label === "cat") {
    const isCat = true;
    return { shot, box: shot.animal({ at, facing, step, isCat }) };
  }

  const isDoorway = id.startsWith("visit");
  const look: Look = { Sam: SAM, Mia: MIA, Alex: ALEX }[name ?? ""] ?? {
    shirt: pick([
      "#4f7cac",
      "#8a9a5b",
      "#b5654a",
      "#6b5b7b",
      "#d9c8a9",
      "#3f4a5a",
    ]),
    trousers: pick(["#3a4658", "#5a4a3c", "#7b8794", "#2f3338"]),
    hair: pick(["#2b2320", "#6b4226", "#a9793f", "#8d8d8d"]),
  };
  const isGoing = isDoorway && path.at(-1)![0][1] < y;
  const person = { ...look, at, step, isGoing };
  return {
    shot,
    box: shot.person({ ...person, facing: isDoorway ? 0 : facing }),
  };
}

/* ---------- the pictures that the web app asks for ---------- */

/** What the cameras show right now, as the live view and all other pages see it. */
export type Now = Record<CameraName, string>;

export function quietNow(time: Time = "day"): Now {
  const garage = shoot("garage", time);
  garage.car({ at: [-0.9, 7.2], along: "y" });
  return {
    front_door: String(shoot("front_door", time)),
    garage: String(garage),
    backyard: String(shoot("backyard", time)),
  };
}

/** The pictures of everything that has happened, by the names that the server uses. */
export async function installPictures(page: Page, now: () => Now) {
  const others = new Map(walks().map((walk) => [walk.id, walk]));
  const answerWith = (
    path: string,
    pattern: RegExp,
    draw: (picture: Picture, url: string) => string,
  ) =>
    page.route(path, (route) => {
      const url = route.request().url();
      const name = pattern.exec(new URL(url).pathname)?.[1] ?? "";
      const other = others.get(name);

      if (!(name in MOMENTS) && !other) {
        return route.fallback();
      }

      const picture = other
        ? walkerPicture(other)
        : pictureOf(name as MomentName);
      const body = draw(picture, url);
      return route.fulfill({ contentType: "image/svg+xml", body });
    });

  await page.route("**/api/*/latest.*", (route) => {
    const camera = new URL(route.request().url()).pathname.split("/").at(-2)!;
    const body = now()[camera as CameraName];
    return route.fulfill({ contentType: "image/svg+xml", body });
  });
  await answerWith(
    "**/api/events/*/{thumbnail,snapshot}*",
    /\/events\/([\w-]+)\//,
    ({ shot, box }, url) =>
      url.includes("thumbnail")
        ? shot.toString(around(box), 320)
        : shot.toString(),
  );
  await answerWith(
    "**/clips/{review,export}/*",
    /\/(?:review|export)\/([\w-]+)\./,
    ({ shot }) => shot.toString(undefined, 640),
  );
  await answerWith(
    "**/clips/messages/*/*",
    /\/messages\/\w+\/([\w-]+)\./,
    ({ shot, box }) => shot.toMessage(box),
  );
}
