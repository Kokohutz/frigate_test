import { isEqual } from "lodash";
import {
  type ReactNode,
  useCallback,
  useEffect,
  useId,
  useMemo,
  useRef,
  useState,
} from "react";
import { useTranslation } from "react-i18next";
import {
  LuPentagon,
  LuScan,
  LuShapes,
  LuSlash,
  LuTrash2,
} from "react-icons/lu";
import { Link } from "react-router-dom";
import ToggleChips from "@/components/input/ToggleChips";
import LooksChips from "@/components/looks/LooksChips";
import SettingsRow from "@/components/settings/SettingsRow";
import { SettingsGroup } from "@/components/settings/SettingsPage";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import { Switch } from "@/components/ui/switch";
import { useCloseOnBack } from "@/hooks/use-close-on-back";
import type { Messages } from "@/hooks/use-messages";
import { useRulePreview } from "@/hooks/use-rule-preview";
import type { RuleText } from "@/hooks/use-rule-text";
import {
  camerasOf,
  findMissing,
  labelsOf,
  makeUnique,
  pickCamera,
  type PlaceKind,
  placeKindOf,
  type RuleKind,
  shapeOf,
  soundsOf,
  withCameras,
  withoutSounds,
  withPlace,
  withSounds,
  zonesOf,
} from "@/lib/messages/rules";
import { keepLooks, LOOK_GROUPS, looksOf } from "@/lib/looks";
import type { Shape } from "@/lib/paths/shape";
import { ALL_SOUNDS } from "@/lib/sounds";
import { cn } from "@/lib/utils";
import type { CameraConfig, FrigateConfig } from "@/types/frigateConfig";
import type { Channel, MessageRule } from "@/types/messages";
import { getTranslatedLabel } from "@/utils/i18n";
import { getAttributeLabels, getIconForLabel } from "@/utils/iconUtil";
import BlockedHint from "./BlockedHint";
import ChannelChips from "./ChannelChips";
import ChannelIcon from "./ChannelIcon";
import ChannelSetup from "./ChannelSetup";
import PushSetup from "./PushSetup";
import RecognitionHint from "./RecognitionHint";
import RuleHours from "./RuleHours";
import RuleNames from "./RuleNames";
import RulePlace from "./RulePlace";
import RulePreview from "./RulePreview";
import SoundHint from "./SoundHint";

/** A rule while somebody works on it. */
export type Draft = {
  rule: MessageRule;
  /** What was chosen, even if there's nothing in it yet. */
  kind: RuleKind;
  place: PlaceKind;
  /** What it was called, null for a new one. */
  original: string | null;
};

type RuleEditorProps = {
  draft: Draft;
  config: FrigateConfig;
  cameras: CameraConfig[];
  /** What the other rules are called. */
  others: string[];
  messages: Messages;
  text: RuleText;
  /** The time zone that will be saved together with a time, or an empty text. */
  timezone: string;
  onSave: (rule: MessageRule) => Promise<void>;
  /** @param draft What gets lost, null if nothing was changed */
  onClose: (draft: Draft | null) => void;
  onDelete: () => void;
};

/** What somebody wants to be told about, and what that would have been lately. */
export default function RuleEditor({
  draft,
  config,
  cameras,
  others,
  messages,
  text,
  timezone,
  onSave,
  onClose,
  onDelete,
}: RuleEditorProps) {
  const { t } = useTranslation(["views/messages", "common"]);
  const id = useId();
  const [rule, setRule] = useState(draft.rule);
  const [kind, setKind] = useState(draft.kind);
  const [place, setPlace] = useState(draft.place);
  const [isSaving, setIsSaving] = useState(false);
  const heading = useRef<HTMLHeadingElement | null>(null);
  // what was chosen comes back if somebody only had a look at the other kind
  const last = useRef<{ seen: MessageRule | null; sounds: string[] }>({
    seen: null,
    sounds: [],
  });
  const missing = findMissing(rule, place, kind);
  const suggestion = makeUnique(text.suggestName(rule), others);
  const { preview, isLoading, hasFailed } = useRulePreview(
    // where it goes changes nothing
    missing && missing !== "channel" ? null : rule,
    rule.start ? timezone : "",
  );

  const change = useCallback(
    (changes: Partial<MessageRule>) =>
      setRule((rule) => ({ ...rule, ...changes })),
    [],
  );

  const chooseKind = (next: RuleKind) => {
    let changed = rule;

    if (next === "sounds") {
      last.current.seen = rule;
      changed = withSounds(rule, last.current.sounds);
    } else if (kind === "sounds") {
      last.current.sounds = rule.sounds;
      changed = withoutSounds(rule, last.current.seen, cameras);
    }

    if (next === "nobody") {
      changed = {
        ...changed,
        nobody: true,
        // these are about somebody
        stays: 0,
        only_unusual: false,
        strangers: false,
        looks: [],
        start: changed.start || "13:00",
        end: changed.end || "15:00",
      };
    } else {
      changed = { ...changed, nobody: false };
    }

    if ((next === "sounds") !== (kind === "sounds")) {
      setPlace(placeKindOf(changed));
    }

    setRule(changed);
    setKind(next);
  };

  const close = () => {
    const isChanged =
      !isEqual(rule, draft.rule) ||
      kind !== draft.kind ||
      place !== draft.place;
    onClose(isChanged ? { ...draft, rule, kind, place } : null);
  };

  useCloseOnBack(close);

  // it takes the place of the list, which may have been scrolled
  useEffect(() => heading.current?.focus(), []);

  const save = async () => {
    setIsSaving(true);
    await onSave({
      ...rule,
      name: makeUnique(rule.name, others) || suggestion,
    });
    setIsSaving(false);
  };

  return (
    // messengers have forms of their own in there
    <div className="flex max-w-5xl flex-col gap-6">
      <h2
        ref={heading}
        className="scroll-mt-20 text-xl font-medium outline-none"
        tabIndex={-1}
      >
        {draft.original === null ? t("editor.new") : t("editor.change")}
      </h2>
      <div className="grid grid-cols-1 gap-6 lg:grid-cols-[minmax(0,1fr)_19rem]">
        <div className="flex min-w-0 flex-col gap-6">
          <SettingsGroup className="flex flex-col gap-5">
            <ToggleChips
              label={t("editor.kind")}
              options={[
                { value: "happens", text: t("editor.happens") },
                { value: "nobody", text: t("editor.nobody") },
                { value: "sounds", text: t("editor.heard") },
              ]}
              chosen={[kind]}
              onChange={([kind]) => chooseKind(kind)}
              isSingle
            />
            <div className="flex flex-col gap-1.5">
              <Label htmlFor={`${id}-name`}>{t("editor.name")}</Label>
              <Input
                id={`${id}-name`}
                className="max-w-md"
                maxLength={80}
                autoComplete="off"
                aria-describedby={`${id}-name-desc`}
                placeholder={suggestion}
                value={rule.name}
                onChange={(event) => change({ name: event.target.value })}
              />
              <p
                id={`${id}-name-desc`}
                className="text-sm text-muted-foreground"
              >
                {t("editor.nameDesc")}
              </p>
            </div>
          </SettingsGroup>
          {kind === "sounds" ? (
            <Heard
              rule={rule}
              config={config}
              cameras={cameras}
              text={text}
              onChange={change}
            />
          ) : (
            <What
              rule={rule}
              config={config}
              cameras={cameras}
              onChange={change}
            />
          )}
          <Where
            rule={rule}
            // nobody knows which part of the picture a sound comes from
            place={kind === "sounds" ? null : place}
            config={config}
            cameras={cameras}
            text={text}
            onChange={setRule}
            onPlace={setPlace}
          />
          <SettingsGroup
            title={t("editor.when")}
            className="flex flex-col gap-5"
          >
            <RuleHours
              hours={rule}
              onChange={change}
              isNeeded={rule.nobody}
              text={text}
            />
            {kind === "happens" && place !== "line" && (
              <Stays
                seconds={rule.stays}
                onChange={(stays) => change({ stays })}
                text={text}
              />
            )}
          </SettingsGroup>
          <How
            rule={rule}
            kind={kind}
            messages={messages}
            text={text}
            onChange={change}
          />
        </div>
        <aside
          className="self-start lg:sticky lg:top-2"
          aria-label={t("preview.title")}
        >
          <SettingsGroup title={t("preview.title")}>
            <RulePreview
              rule={rule}
              preview={preview}
              isLoading={isLoading}
              hasFailed={hasFailed}
              text={text}
            />
          </SettingsGroup>
        </aside>
      </div>
      <div className="sticky bottom-0 z-10 -mx-2 flex flex-wrap items-center gap-2 border-t border-secondary bg-background px-2 py-3">
        {draft.original !== null && (
          <Button
            type="button"
            className="gap-2 text-danger hover:text-danger"
            variant="ghost"
            size="sm"
            disabled={isSaving}
            onClick={onDelete}
          >
            <LuTrash2 aria-hidden className="size-4" />
            <span className="max-xs:sr-only">
              {t("button.delete", { ns: "common" })}
            </span>
          </Button>
        )}
        <p
          id={`${id}-state`}
          role="status"
          className={cn(
            "min-w-28 flex-1 text-right text-sm tabular-nums leading-tight text-muted-foreground",
            // it's also beside the form there
            !missing && "lg:invisible",
          )}
        >
          {missing
            ? text.missingText(missing)
            : preview && !isLoading
              ? t("preview.short", { count: preview.count })
              : ""}
        </p>
        <div className="ml-auto flex gap-2">
          <Button
            type="button"
            variant="outline"
            size="sm"
            disabled={isSaving}
            onClick={close}
          >
            {t("button.cancel", { ns: "common" })}
          </Button>
          <Button
            type="button"
            variant="select"
            size="sm"
            disabled={isSaving || missing !== null}
            aria-describedby={`${id}-state`}
            onClick={save}
          >
            {isSaving
              ? t("button.saving", { ns: "common" })
              : t("button.save", { ns: "common" })}
          </Button>
        </div>
      </div>
    </div>
  );
}

type WhatProps = {
  rule: MessageRule;
  config: FrigateConfig;
  cameras: CameraConfig[];
  onChange: (changes: Partial<MessageRule>) => void;
};

/** The kinds of objects, and who it has to be. */
function What({ rule, config, cameras, onChange }: WhatProps) {
  const { t } = useTranslation(["views/messages"]);
  const id = useId();
  const { objects, names, strangers, looks, nobody, only_unusual } = rule;
  // somebody may only have tried the switch
  const lastNames = useRef(names);

  const labels = useMemo(() => {
    const tracked = labelsOf(
      camerasOf(rule, cameras),
      getAttributeLabels(config),
    );
    // one that's chosen stays, even if no camera tracks it any more
    return [...new Set([...tracked, ...objects])];
  }, [rule, objects, cameras, config]);

  // only for vehicles or animals, or to take back what was chosen before
  const possible = looksOf(objects);
  const lookGroups = LOOK_GROUPS.filter(
    (group) => possible.includes(group) || keepLooks(looks, [group]).length > 0,
  );

  return (
    <SettingsGroup title={t("editor.what")} className="flex flex-col gap-5">
      <div className="flex flex-col gap-2">
        <ToggleChips
          label={t("editor.what")}
          options={labels.map((label) => ({
            value: label,
            text: getTranslatedLabel(label),
            icon: getIconForLabel(label, "object", "size-4 shrink-0"),
          }))}
          chosen={objects}
          onChange={(objects) =>
            onChange({
              objects,
              looks:
                objects.length > 0 ? keepLooks(looks, looksOf(objects)) : looks,
            })
          }
        />
        <p className="text-pretty text-sm text-muted-foreground">
          {t("editor.whatDesc")}{" "}
          <Link
            className="whitespace-nowrap text-primary underline underline-offset-2"
            to="/settings?page=globalObjects"
            target="_blank"
          >
            {t("editor.trackMore")}
          </Link>
        </p>
      </div>
      {!nobody && (
        <SettingsRow
          id={`${id}-strangers`}
          label={t("editor.strangers")}
          desc={t("editor.strangersDesc")}
        >
          <Switch
            id={`${id}-strangers`}
            checked={strangers}
            onCheckedChange={(strangers) => {
              if (strangers) {
                lastNames.current = names;
              }

              onChange({
                strangers,
                names: strangers ? [] : lastNames.current,
              });
            }}
          />
        </SettingsRow>
      )}
      {!nobody && lookGroups.length > 0 && (
        <div className="flex flex-col gap-2">
          <div className="text-md font-medium">{t("looks.title")}</div>
          <p className="text-pretty text-sm text-muted-foreground">
            {t("looks.desc")}
          </p>
          <LooksChips
            groups={lookGroups}
            chosen={looks}
            onChange={(looks) => onChange({ looks })}
          />
        </div>
      )}
      {!strangers && (
        <RuleNames
          config={config}
          names={names}
          onChange={(names) => onChange({ names })}
        />
      )}
      <RecognitionHint rule={rule} />
      {!nobody && (
        <SettingsRow
          id={`${id}-unusual`}
          label={t("editor.unusual")}
          desc={t("editor.unusualDesc")}
        >
          <Switch
            id={`${id}-unusual`}
            checked={only_unusual}
            onCheckedChange={(only_unusual) => onChange({ only_unusual })}
          />
        </SettingsRow>
      )}
    </SettingsGroup>
  );
}

/** The sounds, and what it takes to hear them. */
function Heard({
  rule,
  config,
  cameras,
  text,
  onChange,
}: WhatProps & { text: RuleText }) {
  const { t } = useTranslation(["views/messages"]);
  const { sounds } = rule;
  const heard = soundsOf(camerasOf(rule, cameras));
  // one that's chosen stays, even if nobody listens for it any more
  const options = ALL_SOUNDS.filter(
    (sound) => heard.includes(sound) || sounds.includes(sound),
  );

  return (
    <SettingsGroup title={t("editor.sounds")} className="flex flex-col gap-5">
      <div className="flex flex-col gap-2">
        {options.length > 0 && (
          <ToggleChips
            label={t("editor.sounds")}
            options={options.map((sound) => ({
              value: sound,
              text: text.soundText(sound),
              icon: getIconForLabel(sound, "audio", "size-4 shrink-0"),
            }))}
            chosen={sounds}
            onChange={(sounds) => onChange({ sounds })}
          />
        )}
        <p className="text-pretty text-sm text-muted-foreground">
          {options.length === 0 && `${t("sounds.none")} `}
          <Link
            className="whitespace-nowrap text-primary underline underline-offset-2"
            to="/settings?page=globalSounds"
            target="_blank"
          >
            {t("editor.listenForMore")}
          </Link>
        </p>
      </div>
      <SoundHint rule={rule} config={config} cameras={cameras} />
    </SettingsGroup>
  );
}

type WhereProps = {
  rule: MessageRule;
  /** Null if it can't be about a part of the picture. */
  place: PlaceKind | null;
  config: FrigateConfig;
  cameras: CameraConfig[];
  text: RuleText;
  onChange: (change: (rule: MessageRule) => MessageRule) => void;
  onPlace: (place: PlaceKind) => void;
};

/** The cameras, and which part of their pictures. */
function Where({
  rule,
  place,
  config,
  cameras,
  text,
  onChange,
  onPlace,
}: WhereProps) {
  const { t } = useTranslation(["views/messages"]);
  const isDrawn = place === "line" || place === "area";
  // they come back if somebody only had a look at the others
  const last = useRef<Partial<Record<PlaceKind, Shape | string[]>>>({});
  const chosen = camerasOf(rule, cameras);
  const zones = [...new Set([...zonesOf(chosen), ...rule.zones])];
  const shape = shapeOf(rule);

  // the names of cameras that are gone can only be taken away
  const names = [
    ...new Set([
      ...cameras
        .filter(({ enabled_in_config }) => enabled_in_config)
        .map(({ name }) => name),
      ...rule.cameras,
    ]),
  ];

  const choosePlace = (next: PlaceKind) => {
    if (place) {
      last.current[place] = shape ?? rule.zones;
    }

    onPlace(next);

    if (next === "line" || next === "area") {
      const camera = pickCamera(rule, cameras);
      const shape = last.current[next] as Shape | undefined;
      onChange((rule) =>
        withPlace(
          { ...rule, cameras: camera ? [camera] : [] },
          { shape: rule.cameras[0] === camera ? shape : null },
        ),
      );
    } else {
      const zones =
        next === "zones" ? (last.current.zones as string[] | undefined) : [];
      onChange((rule) => withPlace(rule, { zones }));
    }
  };

  const setShape = useCallback(
    (shape: Shape) => onChange((rule) => withPlace(rule, { shape })),
    [onChange],
  );

  return (
    <SettingsGroup title={t("editor.where")} className="flex flex-col gap-5">
      <Part
        title={t("editor.cameras")}
        description={isDrawn ? undefined : t("editor.camerasDesc")}
      >
        <ToggleChips
          label={t("editor.cameras")}
          options={names.map((name) => ({
            value: name,
            text: text.cameraText(name),
          }))}
          chosen={rule.cameras}
          onChange={(chosen) => {
            // what's drawn belongs to one picture
            last.current = {};
            onChange((rule) => withCameras(rule, chosen, cameras));
          }}
          isSingle={isDrawn}
        />
      </Part>
      {place && (
        <Part title={t("editor.place")}>
          <ToggleChips
            className="max-sm:grid max-sm:grid-cols-2"
            label={t("editor.place")}
            options={[
              {
                value: "anywhere",
                text: t("place.anywhere"),
                icon: <LuScan aria-hidden className="size-4" />,
              },
              {
                value: "zones",
                text: t("place.zones"),
                icon: <LuShapes aria-hidden className="size-4" />,
              },
              {
                value: "line",
                text: t("place.line"),
                icon: <LuSlash aria-hidden className="size-4" />,
              },
              {
                value: "area",
                text: t("place.area"),
                icon: <LuPentagon aria-hidden className="size-4" />,
              },
            ]}
            chosen={[place]}
            onChange={([place]) => choosePlace(place)}
            isSingle
          />
          {place === "zones" &&
            (zones.length > 0 ? (
              <ToggleChips
                label={t("place.zones")}
                options={zones.map((zone) => ({
                  value: zone,
                  text: text.zoneText(zone),
                }))}
                chosen={rule.zones}
                onChange={(zones) =>
                  onChange((rule) => withPlace(rule, { zones }))
                }
              />
            ) : (
              <p className="text-pretty text-sm text-muted-foreground">
                {t("place.noZones")}{" "}
                <Link
                  className="whitespace-nowrap text-primary underline underline-offset-2"
                  to={`/settings?page=masksAndZones&camera=${chosen[0]?.name ?? ""}`}
                  target="_blank"
                >
                  {t("place.makeZones")}
                </Link>
              </p>
            ))}
          {isDrawn && chosen.length === 1 && (
            <RulePlace
              // another picture, or a new shape on the same one
              key={`${chosen[0].name}-${place}`}
              config={config}
              camera={chosen[0]}
              kind={place}
              shape={shape?.kind === place ? shape : null}
              onShape={setShape}
              direction={rule.direction}
              onDirection={(direction) =>
                onChange((rule) => ({ ...rule, direction }))
              }
            />
          )}
        </Part>
      )}
    </SettingsGroup>
  );
}

/** In seconds. */
const STAYS = [0, 10, 30, 60, 120, 300, 600, 1800, 3600];

/** In minutes. */
const PAUSES = [0, 1, 5, 15, 30, 60, 240, 720, 1440];

type StaysProps = {
  seconds: number;
  onChange: (seconds: number) => void;
  text: RuleText;
};

/** For how long somebody has to be there. */
function Stays({ seconds, onChange, text }: StaysProps) {
  const { t } = useTranslation(["views/messages"]);
  const id = useId();

  return (
    <SettingsRow
      id={id}
      label={t("editor.stays")}
      desc={t("editor.staysDesc")}
      stack
    >
      <NumberSelect
        id={id}
        value={seconds}
        options={STAYS}
        onChange={onChange}
        format={(seconds) =>
          seconds === 0
            ? t("editor.atOnce")
            : t("editor.after", { duration: text.durationText(seconds) })
        }
      />
    </SettingsRow>
  );
}

type HowProps = {
  rule: MessageRule;
  kind: RuleKind;
  messages: Messages;
  text: RuleText;
  onChange: (changes: Partial<MessageRule>) => void;
};

/** Where the messages go, and how many of them. */
function How({ rule, kind, messages, text, onChange }: HowProps) {
  const { t } = useTranslation(["views/messages"]);
  const id = useId();
  const { channels, pause, picture } = rule;
  const { status } = messages;
  const unready = channels.filter(
    (channel) => status && !status.channels[channel].is_ready,
  );

  return (
    <SettingsGroup title={t("editor.how")} className="flex flex-col gap-5">
      <Part title={t("editor.channels")}>
        <ChannelChips
          label={t("editor.channels")}
          chosen={channels}
          onChange={(channels) => onChange({ channels })}
          text={text}
        />
        <BlockedHint
          channels={channels.filter(
            (channel) => status?.channels[channel].is_blocked,
          )}
          text={text}
        />
      </Part>
      {unready.map((channel) => (
        <Unready
          key={channel}
          channel={channel}
          messages={messages}
          text={text}
          onDrop={() =>
            onChange({ channels: channels.filter((one) => one !== channel) })
          }
        />
      ))}
      {kind !== "nobody" && (
        <>
          <SettingsRow
            id={`${id}-pause`}
            label={t("editor.pause")}
            desc={t(
              kind === "sounds" ? "editor.pauseSounds" : "editor.pauseDesc",
            )}
            stack
          >
            <NumberSelect
              id={`${id}-pause`}
              value={pause}
              options={PAUSES}
              onChange={(pause) => onChange({ pause })}
              format={(minutes) =>
                minutes === 0
                  ? t("editor.noPause")
                  : text.durationText(minutes * 60)
              }
            />
          </SettingsRow>
          <SettingsRow
            id={`${id}-picture`}
            label={t("editor.picture")}
            desc={t(
              kind === "sounds" ? "editor.pictureSounds" : "editor.pictureDesc",
            )}
          >
            <Switch
              id={`${id}-picture`}
              checked={picture}
              onCheckedChange={(picture) => onChange({ picture })}
            />
          </SettingsRow>
        </>
      )}
    </SettingsGroup>
  );
}

type UnreadyProps = {
  channel: Channel;
  messages: Messages;
  text: RuleText;
  /** Somebody has changed their mind. */
  onDrop: () => void;
};

/** Sets up a channel right where it's needed. */
function Unready({ channel, messages, text, onDrop }: UnreadyProps) {
  const { t } = useTranslation(["views/messages"]);

  return (
    <div className="flex flex-col gap-4 border-t border-border pt-5">
      <h3 className="flex items-center gap-2 text-sm font-medium">
        <ChannelIcon channel={channel} className="size-4 shrink-0" />
        {t("channels.setUpOne", { channel: text.channelText(channel) })}
      </h3>
      {channel === "push" ? (
        <PushSetup messages={messages} text={text} />
      ) : (
        <ChannelSetup
          channel={channel}
          messages={messages}
          text={text}
          // it's not in the way any more then
          onDone={() => {}}
          onCancel={onDrop}
        />
      )}
    </div>
  );
}

type NumberSelectProps = {
  id: string;
  value: number;
  options: number[];
  onChange: (value: number) => void;
  format: (value: number) => string;
};

function NumberSelect({
  id,
  value,
  options,
  onChange,
  format,
}: NumberSelectProps) {
  // the file may have another one
  const all = [...new Set([...options, value])].sort((a, b) => a - b);

  return (
    <Select
      value={String(value)}
      onValueChange={(value) => onChange(Number(value))}
    >
      <SelectTrigger id={id} className="w-full sm:w-44">
        <SelectValue />
      </SelectTrigger>
      <SelectContent>
        {all.map((value) => (
          <SelectItem key={value} value={String(value)}>
            {format(value)}
          </SelectItem>
        ))}
      </SelectContent>
    </Select>
  );
}

type PartProps = {
  title: string;
  description?: string;
  children: ReactNode;
};

/** Several fields that belong together, below their name. */
function Part({ title, description, children }: PartProps) {
  return (
    <div className="flex flex-col gap-3">
      <div className="flex flex-col gap-1">
        <h3 className="text-sm font-medium">{title}</h3>
        {description && (
          <p className="text-pretty text-sm text-muted-foreground">
            {description}
          </p>
        )}
      </div>
      {children}
    </div>
  );
}
