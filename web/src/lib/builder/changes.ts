/** What to write into the config file for a block. */
import setWith from "lodash/setWith";
import xor from "lodash/xor";
import { makeUnique, shorten } from "@/lib/messages/rules";
import type { CameraConfig, FrigateConfig } from "@/types/frigateConfig";
import type { MessageRule } from "@/types/messages";
import { zoneReferenceUpdates } from "@/utils/zoneEdutUtil";
import { isLabelOf, type Look } from "./blocks";
import {
  type AreaCard,
  type Card,
  requiredZones,
  type SavedSettings,
  type Scope,
  writeArea,
} from "./cards";

export type Change = {
  config_data: Record<string, unknown>;
  /** Who has to be told, as names like "front/zones". */
  topics: string[];
};

/** The settings that a change starts from, as they are right before it's saved. */
export type Settings = {
  config: FrigateConfig;
  saved: SavedSettings;
  cameras: CameraConfig[];
};

/** Collects single settings, of which null deletes one. */
class Draft {
  private readonly data: Record<string, unknown> = {};
  private readonly topics = new Set<string>();

  /** @param scope The camera whose own setting it is, or null for the shared one */
  set(scope: Scope, [section, ...path]: string[], value: unknown): this {
    const start = scope === null ? [] : ["cameras", scope];
    // with plain objects even for names that are numbers
    setWith(this.data, [...start, section, ...path], value, Object);
    this.topics.add(`${scope ?? "*"}/${section}`);
    return this;
  }

  setRules(rules: MessageRule[]): this {
    this.data.messages = { rules: rules.map(shorten) };
    return this;
  }

  done(): Change {
    return { config_data: this.data, topics: [...this.topics] };
  }
}

function withLabels(track: string[], look: Look, labels: string[]): string[] {
  const kept = track.filter(
    (label) => !isLabelOf(look, label) || labels.includes(label),
  );
  return [...new Set([...kept, ...labels])];
}

/**
 * Look for some kinds of objects, or for none of a block with an empty list. For all
 * cameras, it also counts for those that have a list of their own.
 */
export function changeLook(
  { config, saved, cameras }: Settings,
  scope: Scope,
  look: Look,
  labels: string[],
): Change {
  const draft = new Draft();

  if (scope === null) {
    draft.set(
      null,
      ["objects", "track"],
      withLabels(config.objects.track, look, labels),
    );
  }

  for (const camera of cameras) {
    const isOwn = saved.cameras[camera.name]?.objects?.track !== undefined;

    if (camera.name === scope || (scope === null && isOwn)) {
      draft.set(
        camera.name,
        ["objects", "track"],
        withLabels(camera.objects.track, look, labels),
      );
    }

    // nothing is found while detection is off
    if (
      labels.length > 0 &&
      !camera.detect.enabled &&
      (scope === null || camera.name === scope)
    ) {
      draft.set(camera.name, ["detect", "enabled"], true);
    }
  }

  return draft.done();
}

/**
 * Record, or don't. For all cameras, those that have recording turned off or their
 * own number of days follow, too.
 */
export function changeRecord(
  { saved }: Settings,
  scope: Scope,
  days: number | null,
): Change {
  const draft = new Draft();
  draft.set(scope, ["record", "enabled"], days !== null);

  if (days !== null) {
    draft.set(scope, ["record", "continuous", "days"], days);
  }

  if (scope === null) {
    for (const [name, { record }] of Object.entries(saved.cameras)) {
      if (record?.enabled !== undefined) {
        draft.set(name, ["record", "enabled"], null);
      }

      if (days !== null && record?.continuous?.days !== undefined) {
        draft.set(name, ["record", "continuous", "days"], null);
      }
    }
  }

  return draft.done();
}

/**
 * Listen for some sounds, or don't with null. For all cameras, those that have
 * settings of their own follow, too.
 */
export function changeSounds(
  { config, saved }: Settings,
  scope: Scope,
  listen: string[] | null,
): Change {
  const draft = new Draft();
  draft.set(scope, ["sounds", "enabled"], listen !== null);

  if (listen !== null) {
    const shared = config.sounds?.listen ?? [];
    const isOwn =
      scope !== null && saved.cameras[scope]?.sounds?.listen !== undefined;

    if (isOwn || xor(listen, shared).length > 0) {
      draft.set(scope, ["sounds", "listen"], listen);
    }
  }

  if (scope === null) {
    for (const [name, { sounds }] of Object.entries(saved.cameras)) {
      if (sounds?.enabled !== undefined) {
        draft.set(name, ["sounds", "enabled"], null);
      }

      if (listen !== null && sounds?.listen !== undefined) {
        draft.set(name, ["sounds", "listen"], null);
      }
    }
  }

  return draft.done();
}

/** Put an area in place, or change one that's there. */
export function changeArea(
  settings: Settings,
  camera: string,
  { kind, name, title, area, isRequired }: AreaCard,
): Change {
  const draft = new Draft();
  const values = { friendly_name: title, coordinates: writeArea(area) };

  if (kind === "ignore") {
    return draft
      .set(camera, ["motion", "mask", name], { ...values, enabled: true })
      .done();
  }

  draft.set(camera, ["zones", name], values);

  const before = requiredZones(settings.config.cameras[camera]);
  const required = before.filter((zone) => zone !== name);

  if (isRequired !== before.includes(name)) {
    draft.set(
      camera,
      ["review", "alerts", "required_zones"],
      isRequired ? [...required, name] : required,
    );
  }

  return draft.done();
}

/** Tell people about something. */
export function addMessage(
  { config }: Settings,
  rule: MessageRule,
  suggestedName: string,
): Change {
  const rules = config.messages?.rules ?? [];
  const names = rules.map(({ name }) => name);
  return new Draft()
    .setRules([...rules, { ...rule, name: makeUnique(suggestedName, names) }])
    .done();
}

/** Change a rule that's there, which others may have done as well meanwhile. */
export function changeMessage(
  { config }: Settings,
  name: string,
  changes: Partial<MessageRule>,
): Change {
  const rules = config.messages?.rules ?? [];
  return new Draft()
    .setRules(
      rules.map((rule) =>
        rule.name === name ? { ...rule, ...changes } : rule,
      ),
    )
    .done();
}

/** Take a block away, or turn it off for a single camera. */
export function removeCard(
  settings: Settings,
  scope: Scope,
  card: Card,
): Change {
  const { config } = settings;

  switch (card.kind) {
    case "record":
      return changeRecord(settings, scope, null);
    case "sounds":
      return changeSounds(settings, scope, null);
    case "message": {
      const rules = config.messages?.rules ?? [];
      return new Draft()
        .setRules(rules.filter(({ name }) => name !== card.rule.name))
        .done();
    }
    case "zone":
    case "ignore": {
      const camera = scope!;
      const draft = new Draft();

      if (card.kind === "ignore") {
        return draft.set(camera, ["motion", "mask", card.name], null).done();
      }

      // whatever is about this zone would no longer be valid
      for (const [section, values] of Object.entries(
        zoneReferenceUpdates(config.cameras[camera], card.name),
      )) {
        draft.set(camera, [section], values);
      }

      return draft.set(camera, ["zones", card.name], null).done();
    }
    default:
      return changeLook(settings, scope, card.kind, []);
  }
}

/** Let a camera do the same as all others again. */
export function shareCard(camera: string, { kind }: Card): Change {
  const draft = new Draft();

  switch (kind) {
    case "record":
      draft.set(camera, ["record", "enabled"], null);
      draft.set(camera, ["record", "continuous"], null);
      break;
    case "sounds":
      draft.set(camera, ["sounds", "enabled"], null);
      draft.set(camera, ["sounds", "listen"], null);
      break;
    default:
      draft.set(camera, ["objects", "track"], null);
  }

  return draft.done();
}

/** Find a name for a new area that no other one has, on any camera. */
export function newAreaName(
  { cameras }: Pick<Settings, "cameras">,
  kind: AreaCard["kind"],
): { name: string; number: number } {
  const taken = new Set(
    cameras.flatMap(({ name, zones, motion }) => [
      name,
      ...Object.keys(kind === "zone" ? zones : (motion.mask ?? {})),
    ]),
  );
  let number = 1;

  while (taken.has(`${kind}_${number}`)) {
    number++;
  }

  return { name: `${kind}_${number}`, number };
}

/** The topics as the server wants them. */
export function topicsOf({ topics }: Change): string[] {
  return topics
    .filter((topic) => !topic.endsWith("/profiles"))
    .map((topic) => `config/cameras/${topic}`);
}

/** What to write for a card, however it was before. */
export function changeCard(
  settings: Settings,
  scope: Scope,
  card: Card,
  suggestedName = "",
): Change {
  switch (card.kind) {
    case "record":
      return changeRecord(settings, scope, card.days);
    case "sounds":
      return changeSounds(settings, scope, card.listen);
    case "zone":
    case "ignore":
      return changeArea(settings, scope!, card);
    case "message": {
      const { name, channels } = card.rule;
      return name
        ? changeMessage(settings, name, { channels })
        : addMessage(settings, card.rule, suggestedName);
    }
    default:
      return changeLook(settings, scope, card.kind, card.labels);
  }
}
