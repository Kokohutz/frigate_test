/** What the settings of a camera mean, as one card for each block. */
import type { Area } from "@/lib/paths/hits";
import type { Place } from "@/lib/paths/way";
import type { CameraConfig, FrigateConfig } from "@/types/frigateConfig";
import type { MessageRule } from "@/types/messages";
import { capitalizeAll } from "@/utils/stringUtil";
import { isLabelOf, type Look, LOOKS } from "./blocks";

/** A camera, or null for all of them. */
export type Scope = string | null;

/** The part of a section that the config file itself has. */
type SavedShared = {
  objects?: { track?: string[] };
  record?: { enabled?: boolean; continuous?: { days?: number } };
  sounds?: { enabled?: boolean; listen?: string[] };
  plates?: { enabled?: boolean };
  packages?: { enabled?: boolean };
};
type SavedCamera = SavedShared & {
  motion?: { mask?: Record<string, unknown> };
  zones?: Record<string, unknown>;
  review?: { alerts?: { required_zones?: string[] | string } };
};

/** What `builder/settings` answers. */
export type SavedSettings = {
  shared: SavedShared;
  cameras: Record<string, SavedCamera>;
};

/** What `builder/last_day` answers. */
export type LastDay = Record<
  string,
  { objects: Record<string, number>; movement: Record<string, number> }
>;

/**
 * Where a setting comes from: the one for all cameras, one that this camera has
 * instead, or something that only a single camera can have.
 */
export type Origin = "shared" | "own" | "only";

type Common = {
  id: string;
  origin: Origin;
  /** If it's about all cameras but only counts for some, these are the ones. */
  onlyOn?: string[];
};

export type LookCard = Common & { kind: Look; labels: string[] };
export type SoundCard = Common & { kind: "sounds"; listen: string[] };
export type AreaCard = Common & {
  kind: "zone" | "ignore";
  /** What it's called in the config file. */
  name: string;
  title: string;
  area: Area;
  /** Only what comes into this zone is worth an alert. */
  isRequired: boolean;
};
/** With 0 days, there are only clips of what happens. */
export type RecordCard = Common & { kind: "record"; days: number };
export type MessageCard = Common & { kind: "message"; rule: MessageRule };

export type Card = LookCard | SoundCard | AreaCard | RecordCard | MessageCard;

/**
 * Read all cards from the settings that are in use.
 *
 * @param silent The cameras that send no sound, so there's nothing to listen to
 */
export function readCards(
  config: FrigateConfig,
  saved: SavedSettings,
  scope: Scope,
  cameras: CameraConfig[],
  silent: string[] = [],
): Card[] {
  const camera = scope === null ? null : config.cameras[scope];
  return camera
    ? readCamera(config, saved, camera, silent)
    : readShared(config, cameras, silent);
}

function readCamera(
  config: FrigateConfig,
  saved: SavedSettings,
  camera: CameraConfig,
  silent: string[],
): Card[] {
  const own = saved.cameras[camera.name] ?? {};
  const cards: Card[] = [];
  const originOf = (isOwn: boolean): Origin => (isOwn ? "own" : "shared");

  for (const kind of LOOKS) {
    const labels = trackedBy(camera, kind);

    if (labels.length > 0) {
      cards.push({
        id: kind,
        kind,
        labels,
        origin: originOf(own.objects?.track !== undefined),
      });
    }
  }

  if (camera.sounds?.enabled && !silent.includes(camera.name)) {
    cards.push({
      id: "sounds",
      kind: "sounds",
      listen: camera.sounds.listen,
      origin: originOf(own.sounds !== undefined),
    });
  }

  const required = requiredZones(camera);

  for (const [name, zone] of Object.entries(camera.zones)) {
    const area = readArea(zone.coordinates, camera);

    if (area) {
      cards.push({
        id: `zone:${name}`,
        kind: "zone",
        origin: "only",
        name,
        title: zone.friendly_name || capitalizeAll(name.replaceAll("_", " ")),
        area,
        isRequired: required.includes(name),
      });
    }
  }

  for (const [name, mask] of Object.entries(camera.motion.mask ?? {})) {
    const area = mask?.enabled && readArea(mask.coordinates, camera);

    if (area) {
      cards.push({
        id: `ignore:${name}`,
        kind: "ignore",
        origin: "only",
        name,
        title: mask.friendly_name || capitalizeAll(name.replaceAll("_", " ")),
        area,
        isRequired: false,
      });
    }
  }

  if (camera.record.enabled) {
    cards.push({
      id: "record",
      kind: "record",
      days: camera.record.continuous?.days ?? 0,
      origin: originOf(own.record !== undefined),
    });
  }

  for (const rule of config.messages?.rules ?? []) {
    if (
      rule.enabled &&
      (rule.cameras.length === 0 || rule.cameras.includes(camera.name))
    ) {
      cards.push({
        id: `message:${rule.name}`,
        kind: "message",
        rule,
        origin: rule.cameras.length === 1 ? "only" : "shared",
      });
    }
  }

  return cards;
}

/** Without anything special about single cameras. */
function readShared(
  config: FrigateConfig,
  cameras: CameraConfig[],
  silent: string[],
): Card[] {
  const cards: Card[] = [];
  const names = cameras.map(({ name }) => name);
  const onlyOn = (having: CameraConfig[]) =>
    having.length < cameras.length
      ? { onlyOn: having.map(({ name }) => name) }
      : {};

  for (const kind of LOOKS) {
    const having = cameras.filter(
      (camera) => trackedBy(camera, kind).length > 0,
    );

    if (having.length > 0) {
      const shared = config.objects.track.filter((label) =>
        isLabelOf(kind, label),
      );
      cards.push({
        id: kind,
        kind,
        labels: shared.length > 0 ? shared : trackedBy(having[0], kind),
        origin: "shared",
        ...onlyOn(having),
      });
    }
  }

  const listening = cameras.filter(({ sounds }) => sounds?.enabled);

  if (listening.some(({ name }) => !silent.includes(name))) {
    cards.push({
      id: "sounds",
      kind: "sounds",
      listen: config.sounds?.listen ?? [],
      origin: "shared",
      ...onlyOn(listening),
    });
  }

  const recording = cameras.filter(({ record }) => record.enabled);

  if (recording.length > 0) {
    cards.push({
      id: "record",
      kind: "record",
      days: config.record.continuous?.days ?? 0,
      origin: "shared",
      ...onlyOn(recording),
    });
  }

  for (const rule of config.messages?.rules ?? []) {
    const isForAll =
      rule.cameras.length === 0 ||
      names.every((name) => rule.cameras.includes(name));

    if (rule.enabled && isForAll) {
      cards.push({
        id: `message:${rule.name}`,
        kind: "message",
        rule,
        origin: "shared",
      });
    }
  }

  return cards;
}

export function trackedBy({ objects }: CameraConfig, look: Look): string[] {
  return objects.track.filter((label) => isLabelOf(look, label));
}

export function requiredZones({ review }: CameraConfig): string[] {
  const zones: string[] | string | undefined = review.alerts.required_zones;
  return typeof zones === "string" ? [zones] : (zones ?? []);
}

/**
 * Read the corners of an area as shares of the picture. In old config files, they
 * can also be pixels.
 */
export function readArea(
  coordinates: string | string[],
  { detect }: Pick<CameraConfig, "detect">,
): Area | null {
  const values = [coordinates].flat().join(",").split(",").map(Number);

  if (values.length < 6 || values.length % 2 || values.some(Number.isNaN)) {
    return null;
  }

  const isInPixels = values.some((value) => value > 1);
  const [width, height] = isInPixels ? [detect.width, detect.height] : [1, 1];

  return Array.from({ length: values.length / 2 }, (_, i): Place => [
    Math.min(1, values[2 * i] / width),
    Math.min(1, values[2 * i + 1] / height),
  ]);
}

export function writeArea(area: Area): string {
  return area
    .flat()
    .map((value) => Math.round(value * 1000) / 1000)
    .join(",");
}
