import { readShape, Shape, writePlaces } from "@/lib/paths/shape";
import { PACKAGES } from "@/lib/packages";
import { ALL_SOUNDS, getSoundLabels, isAlarm } from "@/lib/sounds";
import type { CameraConfig } from "@/types/frigateConfig";
import {
  type Channel,
  CHANNELS,
  type MessageRule,
  type MessagesStatus,
  type Weekday,
  WEEKDAYS,
} from "@/types/messages";

/** The settings of a rule unless somebody chooses others, the same as on the server. */
const USUAL: MessageRule = {
  name: "",
  enabled: true,
  objects: [],
  sounds: [],
  names: [],
  strangers: false,
  looks: [],
  cameras: [],
  zones: [],
  line: "",
  direction: "any",
  area: "",
  stays: 0,
  only_unusual: false,
  nobody: false,
  start: "",
  end: "",
  days: [],
  pause: 5,
  picture: true,
  channels: ["push"],
};

const LONGEST_NAME = 80;

/** More messages than this in a week are a nuisance. */
export const TOO_MANY = 70;

export function makeRule(changes: Partial<MessageRule>): MessageRule {
  return { ...USUAL, ...changes };
}

/** Get the channels of the newest rule, or else those that work already. */
export function getUsualChannels(
  rules: MessageRule[],
  status?: MessagesStatus,
): Channel[] {
  const works = (channel: Channel) => {
    const now = status?.channels[channel];
    return !!now?.is_ready && !now.is_blocked;
  };
  const { channels } = rules.at(-1) ?? { channels: CHANNELS.filter(works) };
  return channels.length > 0 ? channels : ["push"];
}

/** Whether two rules are about the same, whenever it happens and whoever is told. */
export function isAboutTheSame(one: MessageRule, other: MessageRule): boolean {
  const write = (rule: MessageRule) =>
    JSON.stringify([
      [rule.line, rule.area, rule.direction, rule.stays],
      [rule.only_unusual, rule.nobody, rule.strangers],
      [
        ...[rule.cameras, rule.zones, rule.objects, rule.names, rule.sounds],
        rule.looks,
      ].map((names) => [...names].sort()),
    ]);

  return write(one) === write(other);
}

/**
 * Whether one of these rules already tells about everything that another one would.
 *
 * For sounds and packages, it may be about more of them, and about more cameras. If it
 * only works at certain times, it doesn't count: somebody would rely on it, and miss an
 * alarm.
 */
export function isToldAlready(rules: MessageRule[], rule: MessageRule) {
  return rules
    .filter(({ enabled }) => enabled)
    .some((other) =>
      rule.sounds.length > 0 || isAboutPackages(rule)
        ? alwaysTellsAbout(other, rule)
        : isAboutTheSame(other, rule),
    );
}

/** Whether a rule is about nothing but packages that are left or taken. */
export function isAboutPackages({
  objects,
}: Pick<MessageRule, "objects">): boolean {
  return objects.length > 0 && objects.every((one) => PACKAGES.includes(one));
}

function alwaysTellsAbout(other: MessageRule, wanted: MessageRule): boolean {
  const { start, days, sounds, objects, cameras } = other;
  const isLimited = !isAboutTheSame(
    { ...other, sounds: [], objects: [], cameras: [] },
    { ...wanted, sounds: [], objects: [], cameras: [] },
  );
  return (
    !start &&
    !isLimited &&
    (days.length === 0 || days.length === WEEKDAYS.length) &&
    wanted.sounds.every((sound) => sounds.includes(sound)) &&
    wanted.objects.every((label) => objects.includes(label)) &&
    (cameras.length === 0 ||
      (wanted.cameras.length > 0 &&
        wanted.cameras.every((camera) => cameras.includes(camera))))
  );
}

/** Leave out everything that's as usual, so the settings file stays easy to read. */
export function shorten(rule: MessageRule): Partial<MessageRule> {
  return Object.fromEntries(
    Object.entries(rule).filter(
      ([key, value]) =>
        JSON.stringify(value) !==
        JSON.stringify(USUAL[key as keyof MessageRule]),
    ),
  );
}

/** What a rule waits for: somebody who comes, nobody who does, or something to hear. */
export type RuleKind = "happens" | "nobody" | "sounds";

export function ruleKindOf({
  nobody,
  sounds,
}: Pick<MessageRule, "nobody" | "sounds">): RuleKind {
  if (sounds.length > 0) {
    return "sounds";
  }

  return nobody ? "nobody" : "happens";
}

/** What a rule says about those who can be seen. Sounds have none of that. */
const seenOf = ({
  objects,
  names,
  strangers,
  looks,
  zones,
  line,
  direction,
  area,
  stays,
  only_unusual,
  nobody,
}: MessageRule) => ({
  ...{ objects, names, strangers, looks, zones, line, direction },
  ...{ area, stays, only_unusual, nobody },
});

/** Make it a rule about sounds, whatever it was about before. */
export function withSounds(rule: MessageRule, sounds: string[]): MessageRule {
  return { ...rule, ...seenOf(USUAL), sounds };
}

/**
 * Make it a rule about what can be seen.
 *
 * @param before What it was like when it was about that, if it ever was
 */
export function withoutSounds(
  rule: MessageRule,
  before: MessageRule | null,
  all: CameraConfig[],
): MessageRule {
  const { cameras, ...rest } = rule;
  const next = {
    ...rest,
    ...seenOf(before ?? USUAL),
    sounds: [],
    cameras: before?.cameras ?? [],
  };
  // somebody may have chosen other cameras meanwhile
  return withCameras(next, cameras, all);
}

/** Which part of the picture a rule is about. */
export type PlaceKind = "anywhere" | "zones" | "line" | "area";

export function placeKindOf({ zones, line, area }: MessageRule): PlaceKind {
  if (line) {
    return "line";
  }

  return area ? "area" : zones.length > 0 ? "zones" : "anywhere";
}

/** The line or the area of a rule, for the picture of its camera. */
export function shapeOf({
  line,
  area,
}: Pick<MessageRule, "line" | "area">): Shape | null {
  // the same places as in the address of a page, but with commas
  const read = (places: string) => places.replaceAll(",", "_") || null;
  return readShape(read(line), read(area));
}

/** Change where a rule is about. Without anything, it's about the whole picture. */
export function withPlace(
  rule: MessageRule,
  { shape = null, zones = [] }: { shape?: Shape | null; zones?: string[] },
): MessageRule {
  const places = shape ? writePlaces(shape.places).replaceAll("_", ",") : "";
  const isLine = shape?.kind === "line";

  return {
    ...rule,
    zones,
    line: isLine ? places : "",
    direction: isLine ? rule.direction : "any",
    area: shape?.kind === "area" ? places : "",
    // nobody can stay on a line
    stays: isLine ? 0 : rule.stays,
  };
}

/** Change the cameras. What was chosen in the picture of another one goes. */
export function withCameras(
  rule: MessageRule,
  cameras: string[],
  all: CameraConfig[],
): MessageRule {
  const next = { ...rule, cameras };
  const isSame = cameras.length === 1 && cameras[0] === rule.cameras[0];

  if (shapeOf(rule)) {
    return isSame ? next : withPlace(next, {});
  }

  const known = zonesOf(camerasOf(next, all));
  return withPlace(next, {
    zones: rule.zones.filter((zone) => known.includes(zone)),
  });
}

/** The cameras that a rule is about, without those that are gone. */
export function camerasOf(
  { cameras }: Pick<MessageRule, "cameras">,
  all: CameraConfig[],
): CameraConfig[] {
  return all.filter(({ name }) => !cameras.length || cameras.includes(name));
}

/** The camera to draw on: one of the rule, or the first one that can see somebody. */
export function pickCamera(
  { cameras }: Pick<MessageRule, "cameras">,
  all: CameraConfig[],
): string | undefined {
  const known = all.filter(({ name }) => cameras.includes(name));
  return (known[0] ?? all.find(canDetect) ?? all[0])?.name;
}

export function zonesOf(cameras: CameraConfig[]): string[] {
  return [...new Set(cameras.flatMap(({ zones }) => Object.keys(zones)))];
}

/**
 * What can be seen at some cameras, without what's only a part of something else, like a
 * face.
 */
export function labelsOf(
  cameras: CameraConfig[],
  attributes: string[],
): string[] {
  const labels = cameras.flatMap(({ objects, packages }) => [
    ...objects.track.filter((label) => !attributes.includes(label)),
    ...(packages?.enabled ? PACKAGES : []),
  ]);
  return [...new Set(labels)];
}

/** What somebody listens for at some cameras, be it the server or others. */
export function soundsOf(cameras: CameraConfig[]): string[] {
  const all = new Set(cameras.flatMap(getSoundLabels));
  return ALL_SOUNDS.filter((sound) => all.has(sound));
}

/** What a rule still needs before it can be used. */
export type Missing =
  "sounds" | "zones" | "camera" | "shape" | "time" | "channel";

/**
 * @param place Where somebody wants it to be about, even if there's nothing in it yet
 * @param kind The same for what it waits for
 */
export function findMissing(
  rule: MessageRule,
  place: PlaceKind,
  kind: RuleKind = ruleKindOf(rule),
): Missing | null {
  const { nobody, start, end, sounds, zones, cameras, channels } = rule;

  if (kind === "sounds" && sounds.length === 0) {
    return "sounds";
  }

  if (place === "zones" && zones.length === 0) {
    return "zones";
  }

  if (place === "line" || place === "area") {
    if (cameras.length !== 1) {
      return "camera";
    }

    if (place !== placeKindOf(rule)) {
      return "shape";
    }
  }

  if (start || end ? !start || !end || start === end : nobody) {
    return "time";
  }

  return channels.length > 0 ? null : "channel";
}

/** Names are how people tell the rules apart, so the server wants different ones. */
export function makeUnique(name: string, others: string[]): string {
  const taken = new Set(others.map((other) => other.toLowerCase()));
  const start = name
    .trim()
    .replace(/\s+/g, " ")
    .slice(0, LONGEST_NAME - 4);
  let unique = start;

  for (let i = 2; taken.has(unique.toLowerCase()); i++) {
    unique = `${start} ${i}`;
  }

  return unique;
}

/** Why a rule doesn't tell anybody anything, or less than it seems. */
export type RuleIssue =
  | { kind: "camera_gone"; camera: string }
  | { kind: "zone_gone"; zone: string }
  | { kind: "no_detection" }
  | { kind: "not_tracked"; label: string }
  | { kind: "no_packages" }
  | { kind: "no_listening" }
  | { kind: "not_listened"; sound: string }
  | { kind: "no_channel" }
  | { kind: "not_ready"; channel: Channel }
  | { kind: "blocked" };

function canDetect({ enabled, detect }: CameraConfig): boolean {
  return enabled && detect.enabled;
}

/** Find what keeps a rule from working. The settings of the rest may have changed. */
export function findIssues(
  rule: MessageRule,
  all: CameraConfig[],
  status?: MessagesStatus,
): RuleIssue[] {
  const issues: RuleIssue[] = [];
  const cameras = camerasOf(rule, all);
  const gone = rule.cameras.find(
    (camera) => !all.some(({ name }) => name === camera),
  );

  if (gone) {
    issues.push({ kind: "camera_gone", camera: gone });
  }

  if (cameras.length > 0 && rule.sounds.length > 0) {
    const heard = soundsOf(cameras.filter(({ enabled }) => enabled));
    const sound = rule.sounds.find((sound) => !heard.includes(sound));

    if (heard.length === 0) {
      issues.push({ kind: "no_listening" });
    } else if (sound) {
      issues.push({ kind: "not_listened", sound });
    }
  } else if (cameras.length > 0) {
    const zone = rule.zones.find((zone) => !zonesOf(cameras).includes(zone));
    const tracked = labelsOf(cameras, []);
    const label = rule.objects.find((label) => !tracked.includes(label));

    if (zone) {
      issues.push({ kind: "zone_gone", zone });
    }

    if (!cameras.some(canDetect)) {
      issues.push({ kind: "no_detection" });
    } else if (label) {
      issues.push(
        PACKAGES.includes(label)
          ? { kind: "no_packages" }
          : { kind: "not_tracked", label },
      );
    }
  }

  if (rule.channels.length === 0) {
    issues.push({ kind: "no_channel" });
  }

  for (const channel of rule.channels) {
    if (status && !status.channels[channel].is_ready) {
      issues.push({ kind: "not_ready", channel });
    }
  }

  // one that only loses some of its channels still tells somebody
  if (
    rule.channels.length > 0 &&
    rule.channels.every((channel) => status?.channels[channel].is_blocked)
  ) {
    issues.push({ kind: "blocked" });
  }

  return issues;
}

/** Something to start from. */
export type TemplateKey =
  | "night"
  | "stranger"
  | "alarm"
  | "car"
  | "package"
  | "stays"
  | "line"
  | "unusual"
  | "nobody";

const SCHOOL_DAYS: Weekday[] = WEEKDAYS.slice(0, 5);

export type Template = {
  key: TemplateKey;
  changes: Partial<MessageRule>;
  /** For a place that's still to be found. */
  place?: PlaceKind;
};

/**
 * The rules that many people want, as far as they make sense with these cameras.
 *
 * @param arePeopleRecognized Whether anybody finds out who somebody is
 */
export function getTemplates(
  cameras: CameraConfig[],
  arePeopleRecognized = false,
): Template[] {
  const first = pickCamera({ cameras: [] }, cameras);
  const tracked = labelsOf(cameras, []);
  const person = tracked.includes("person") ? ["person"] : [];
  const alarms = soundsOf(cameras).filter(isAlarm);
  const templates: Template[] = [
    {
      key: "night",
      changes: { objects: person, start: "22:00", end: "06:00" },
    },
  ];

  if (arePeopleRecognized && person.length > 0) {
    templates.push({
      key: "stranger",
      changes: { objects: person, strangers: true },
    });
  }

  if (alarms.length > 0) {
    templates.push({ key: "alarm", changes: { sounds: alarms } });
  }

  if (tracked.includes("car")) {
    templates.push({ key: "car", changes: { objects: ["car"] } });
  }

  if (tracked.some((label) => PACKAGES.includes(label))) {
    templates.push({ key: "package", changes: { objects: PACKAGES } });
  }

  templates.push({ key: "stays", changes: { objects: person, stays: 60 } });

  if (first) {
    templates.push({
      key: "line",
      changes: { objects: person, cameras: [first] },
      place: "line",
    });
  }

  if (cameras.some(({ review }) => review.unusual?.enabled)) {
    templates.push({ key: "unusual", changes: { only_unusual: true } });
  }

  templates.push({
    key: "nobody",
    changes: {
      objects: person,
      nobody: true,
      start: "13:00",
      end: "15:00",
      days: SCHOOL_DAYS,
    },
  });

  return templates;
}
