import { useEffect, useMemo, useRef, useState } from "react";
import { useTranslation } from "react-i18next";
import { getWsTopicValue, subscribeWsTopic } from "@/api/ws";
import type { Note } from "@/hooks/use-builder";
import type { BuilderText } from "@/hooks/use-builder-text";
import type { RuleText } from "@/hooks/use-rule-text";
import { useTimeText } from "@/hooks/use-time-text";
import type { Scope } from "@/lib/builder/cards";
import type { FrigateConfig } from "@/types/frigateConfig";
import type { FrigateEvent } from "@/types/ws";
import { getTranslatedLabel } from "@/utils/i18n";

const LINES = 4;

type FeedProps = {
  config: FrigateConfig;
  scope: Scope;
  notes: Note[];
  text: BuilderText;
  ruleText: RuleText;
};

type Sighting = {
  key: string;
  time: number;
  camera: string;
  label: string;
  /** The last zone that it has come into. */
  zone: string | null;
};

/** What the cameras find while somebody is here, and what became of the blocks. */
export default function Feed({
  config,
  scope,
  notes,
  text,
  ruleText,
}: FeedProps) {
  const { t } = useTranslation(["views/builder"]);
  const timeText = useTimeText();
  const sightings = useSightings();

  const lines = useMemo(() => {
    const onCamera = (camera: Scope, text: string) =>
      camera !== null && camera !== scope
        ? t("feed.onCamera", { camera: ruleText.cameraText(camera), text })
        : text;

    return [
      ...sightings
        .filter(({ camera }) => scope === null || camera === scope)
        .map(({ key, time, camera, label, zone }) => {
          const what = getTranslatedLabel(label);
          const seen = zone
            ? t("feed.inZone", { what, zone: ruleText.zoneText(zone) })
            : what;
          return {
            key,
            time,
            text: onCamera(
              camera,
              config.cameras[camera]?.record.enabled
                ? t("feed.recorded", { text: seen })
                : seen,
            ),
          };
        }),
      ...notes.map(({ id, time, scope, card, what }) => ({
        key: `note-${id}`,
        time,
        text: onCamera(
          scope,
          t(`feed.note.${what}`, { block: text.cardText(card) }),
        ),
      })),
    ]
      .sort((a, b) => b.time - a.time)
      .slice(0, LINES);
  }, [config, notes, ruleText, scope, sightings, t, text]);

  return (
    <section aria-label={t("feed.title")} className="flex flex-col gap-1.5">
      <h3 className="text-sm font-medium text-muted-foreground">
        {t("feed.title")}
      </h3>
      {lines.length > 0 ? (
        <ul className="flex flex-col gap-1 text-sm">
          {lines.map(({ key, time, text }) => (
            <li
              key={key}
              className="flex gap-3 duration-200 animate-in fade-in motion-reduce:animate-none"
            >
              <time className="shrink-0 tabular-nums text-muted-foreground">
                {timeText(time, "second")}
              </time>
              <span className="min-w-0 text-pretty">{text}</span>
            </li>
          ))}
        </ul>
      ) : (
        <p className="text-sm">{t("feed.waiting")}</p>
      )}
    </section>
  );
}

/** Everybody who comes into a picture or into a zone from now on. */
function useSightings(): Sighting[] {
  const [sightings, setSightings] = useState<Sighting[]>([]);
  const known = useRef(new Map<string, number>());

  useEffect(
    () =>
      subscribeWsTopic("events", () => {
        const value = getWsTopicValue("events");

        if (!value) {
          return;
        }

        const { type, after } = JSON.parse(value as string) as FrigateEvent;
        const zones = after.entered_zones ?? [];
        const before = known.current.get(after.id);

        if (type === "end") {
          known.current.delete(after.id);
          return;
        }

        if (
          after.false_positive ||
          (before !== undefined && before >= zones.length)
        ) {
          return;
        }

        known.current.set(after.id, zones.length);
        setSightings((sightings) =>
          [
            {
              key: `${after.id}-${zones.length}`,
              time: Date.now() / 1000,
              camera: after.camera,
              label: after.label,
              zone: zones.at(-1) ?? null,
            },
            ...sightings,
          ].slice(0, 5 * LINES),
        );
      }),
    [],
  );

  return sightings;
}
