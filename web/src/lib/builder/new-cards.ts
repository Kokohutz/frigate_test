/** What a block starts with when somebody adds it. */
import { getUsualChannels, makeRule } from "@/lib/messages/rules";
import type { Area } from "@/lib/paths/hits";
import type { MessagesStatus } from "@/types/messages";
import { type AreaKind, knownLabels, type Look, usualLabels } from "./blocks";
import { type AreaCard, type Card, requiredZones, type Scope } from "./cards";
import { newAreaName, type Settings } from "./changes";

const USUAL_DAYS = 7;

export function newLook(
  { config }: Settings,
  scope: Scope,
  kind: Look,
): Card | null {
  const labels = usualLabels(kind, knownLabels(config));
  return labels.length > 0
    ? { id: kind, kind, labels, origin: originFor(scope) }
    : null;
}

export function newSounds({ config }: Settings, scope: Scope): Card {
  return {
    id: "sounds",
    kind: "sounds",
    listen: config.sounds?.listen ?? [],
    origin: originFor(scope),
  };
}

export function newRecord({ config }: Settings, scope: Scope): Card {
  return {
    id: "record",
    kind: "record",
    days: config.record.continuous?.days || USUAL_DAYS,
    origin: originFor(scope),
  };
}

export function newArea(
  settings: Settings,
  kind: AreaKind,
  area: Area,
  titleOf: (number: number) => string,
): AreaCard {
  const { name, number } = newAreaName(settings, kind);
  return {
    id: `${kind}:${name}`,
    kind,
    name,
    title: titleOf(number),
    area,
    isRequired: kind === "zone",
    origin: "only",
  };
}

/** A message about what's looked for, and where that counts. */
export function newMessage(
  { config, cameras }: Settings,
  scope: Scope,
  status: MessagesStatus | undefined,
): Card {
  const camera = scope === null ? null : config.cameras[scope];
  const tracked = camera
    ? camera.objects.track
    : cameras.flatMap(({ objects }) => objects.track);

  return {
    id: "message:",
    kind: "message",
    origin: scope === null ? "shared" : "only",
    rule: makeRule({
      // people are what matters most, everything else is a part of the rule's settings
      objects: tracked.includes("person") ? ["person"] : [...new Set(tracked)],
      cameras: scope === null ? [] : [scope],
      zones: camera ? requiredZones(camera) : [],
      channels: getUsualChannels(config.messages?.rules ?? [], status),
    }),
  };
}

function originFor(scope: Scope) {
  return scope === null ? "shared" : "own";
}
