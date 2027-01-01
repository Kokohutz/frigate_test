import { useMemo } from "react";
import { useTranslation } from "react-i18next";
import type { Card, Scope } from "@/lib/builder/cards";
import type { Finding, Fix } from "@/lib/builder/trials";
import type { RuleText } from "@/hooks/use-rule-text";
import { getTranslatedLabel } from "@/utils/i18n";
import { getShortUnitSize } from "@/utils/storageUtil";
import { formatList } from "@/utils/stringUtil";

/** Puts into words what a block does, and how its test went. */
export function useBuilderText({
  cameraText,
  channelText,
  troubleText,
}: RuleText) {
  const { t, i18n } = useTranslation(["views/builder"]);

  return useMemo(() => {
    const percent = (share: number) =>
      new Intl.NumberFormat(i18n.language, {
        style: "percent",
        maximumFractionDigits: share < 0.1 ? 1 : 0,
      }).format(share);
    const size = (value: number) => getShortUnitSize(value, i18n.language);
    const daysText = (count: number) =>
      count > 0 ? t("days", { count }) : t("clipsOnly");

    const areaText = (
      kind: Card["kind"],
      {
        isGood,
        isUnknown,
        count,
        total,
        share = 0,
        who,
      }: Extract<Finding, { kind: "area" }>["verdict"],
    ): string => {
      if (kind === "zone") {
        if (isUnknown) {
          return t("finding.zoneUnknown");
        }

        if (!isGood) {
          return t("finding.zoneNobody", { total });
        }

        return who === "people"
          ? t("finding.zonePeople", { count, total })
          : t("finding.zoneObjects", { count, total });
      }

      if (!isGood && count > 0) {
        return who === "people"
          ? t("finding.ignoreHides", { count, total })
          : t("finding.ignoreHidesObjects", { count, total });
      }

      if (isUnknown) {
        return t("finding.ignoreUnknown");
      }

      return share > 0
        ? t("finding.ignoreGood", { share: percent(share) })
        : t("finding.ignoreNothing");
    };

    const findingText = (
      { kind }: Card,
      finding: Finding,
      scope: Scope,
      days: number,
    ): string => {
      switch (finding.kind) {
        case "seen":
          return t("finding.seen", {
            what: getTranslatedLabel(finding.label),
            pictures: finding.pictures,
            of: finding.of,
            camera: cameraText(finding.camera),
          });
        case "seenBefore":
          return t("finding.seenBefore", { count: finding.count });
        case "noPicture":
        case "noRecording":
        case "noStream":
          return t(`finding.${finding.kind}`, {
            camera: cameraText(finding.camera),
          });
        case "area":
          return areaText(kind, finding.verdict);
        case "recorded":
          return [
            finding.seconds === null
              ? t("finding.recording")
              : t("finding.recorded", { count: finding.seconds }),
            finding.size !== null &&
              finding.room !== null &&
              t("finding.recordSize", {
                count: days,
                size: size(finding.size),
                room: t("days", { count: finding.room }),
              }),
          ]
            .filter(Boolean)
            .join(" ");
        case "tooBig":
          return [
            t("finding.tooBig", {
              count: finding.days,
              size: size(finding.size),
              space: size(finding.space),
            }),
            t("finding.tooBigRoom", { count: finding.room }),
          ].join(" ");
        case "tooFull":
          return t("finding.tooFull", {
            size: size(finding.size),
            space: size(finding.space),
          });
        case "sound":
          return [
            scope === null
              ? t("finding.soundAll", { count: finding.cameras.length })
              : t("finding.sound"),
            t(`finding.listeners.${finding.listeners}`),
            finding.silent.length > 0 &&
              t("finding.silent", {
                cameras: formatList(finding.silent.map(cameraText)),
              }),
          ]
            .filter(Boolean)
            .join(" ");
        case "noSound":
          return scope === null
            ? t("finding.noSoundAll")
            : t("finding.noSound");
        case "soundElsewhere":
          return t("finding.soundElsewhere", {
            camera: cameraText(finding.camera),
          });
        case "sent":
          return t("finding.sent", {
            channels: formatList(finding.channels.map(channelText)),
          });
        case "notSent":
          return t("finding.notSent", {
            channel: channelText(finding.channel),
            trouble: finding.answer.success
              ? ""
              : troubleText(finding.channel, finding.answer.trouble),
          });
        case "error":
          return t("finding.error", { message: finding.message });
        default:
          return t(`finding.${finding.kind}`);
      }
    };

    const fixText = ({ kind }: Card, fix: Fix): string => {
      switch (fix.kind) {
        case "days":
          return fix.days > 0
            ? t("action.days", { count: fix.days })
            : t("action.onlyClips");
        case "people":
          return t("action.people");
        case "place":
          return kind === "zone"
            ? t("action.placeZone")
            : t("action.placeIgnore");
        case "channel":
          return t("action.without", { channel: channelText(fix.without) });
        case "page":
          return t(`action.${fix.page}`);
      }
    };

    /** What a card is called. There can be several areas and messages. */
    const cardText = (card: Card): string =>
      card.kind === "zone" || card.kind === "ignore"
        ? card.title
        : t(`block.${card.kind}`);

    return { cardText, daysText, findingText, fixText, percent };
  }, [cameraText, channelText, i18n.language, t, troubleText]);
}

export type BuilderText = ReturnType<typeof useBuilderText>;
