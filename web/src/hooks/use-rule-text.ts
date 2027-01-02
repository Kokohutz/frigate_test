import { useMemo } from "react";
import { useTranslation } from "react-i18next";
import { useDateLocale } from "@/hooks/use-date-locale";
import { useTimeFormat } from "@/hooks/use-date-utils";
import { useLooksText } from "@/hooks/use-looks-text";
import { useDirectionText } from "@/hooks/use-direction-text";
import {
  isAboutPackages,
  type Missing,
  placeKindOf,
  type RuleIssue,
  shapeOf,
} from "@/lib/messages/rules";
import { PACKAGES } from "@/lib/packages";
import { angleTo } from "@/lib/paths/direction";
import { kindOf } from "@/lib/paths/kinds";
import { hasPlate } from "@/lib/plates";
import { isAlarm } from "@/lib/sounds";
import type { FrigateConfig } from "@/types/frigateConfig";
import {
  type Channel,
  type MessageRule,
  type MessageTrouble,
  type Weekday,
  WEEKDAYS,
} from "@/types/messages";
import { formatUnixTimestampToDateTime } from "@/utils/dateUtil";
import { getTranslatedLabel } from "@/utils/i18n";
import { capitalizeAll, formatList } from "@/utils/stringUtil";

const MINUTE = 60;
const HOUR = 60 * MINUTE;
const DAY = 24 * HOUR;

/** A Monday. */
const MONDAY = Date.UTC(2024, 0, 1);

/** How many cameras or other things are named, instead of only counted. */
const FEW = 2;
/** The same for sounds, of which most rules have several. */
const FEW_SOUNDS = 3;

/** Returns functions that put the rules of the messages into words. */
export function useRuleText(config?: FrigateConfig) {
  const { t, i18n } = useTranslation(["views/messages", "common"]);
  const timeFormat = useTimeFormat(config);
  const locale = useDateLocale();
  const directionText = useDirectionText();
  const { lookText } = useLooksText();

  return useMemo(() => {
    const cameraText = (camera: string) =>
      config?.cameras[camera]?.friendly_name || capitalizeAll(camera);

    /** The same zone may be in the picture of several cameras. */
    const zoneText = (zone: string) =>
      Object.values(config?.cameras ?? {}).find(({ zones }) => zones[zone])
        ?.zones[zone].friendly_name || capitalizeAll(zone);

    const channelText = (channel: Channel) => t(`channel.${channel}.name`);

    /** @param time Like "22:00" */
    const clockText = (time: string) => {
      const [hours, minutes] = time.split(":").map(Number);
      return formatUnixTimestampToDateTime(hours * HOUR + minutes * MINUTE, {
        timezone: "UTC",
        date_format:
          timeFormat === "24hour"
            ? t("time.formattedTimestampHourMinute.24hour", { ns: "common" })
            : t("time.formattedTimestampHourMinute.12hour", { ns: "common" }),
        locale,
      });
    };

    const durationText = (seconds: number) => {
      if (seconds % HOUR === 0) {
        const count = seconds / HOUR;
        return t("time.hour", { count, time: count, ns: "common" });
      }

      if (seconds % MINUTE === 0) {
        const count = seconds / MINUTE;
        return t("time.minute", { count, time: count, ns: "common" });
      }

      return t("time.second", { count: seconds, time: seconds, ns: "common" });
    };

    const dayText = (day: Weekday, width: "short" | "long") =>
      new Intl.DateTimeFormat(i18n.language, {
        weekday: width,
        timeZone: "UTC",
      }).format(MONDAY + WEEKDAYS.indexOf(day) * DAY * 1000);

    /** Like "Mon – Fri" or "Tue and Thu". */
    const daysText = (days: Weekday[]) => {
      const sorted = WEEKDAYS.filter((day) => days.includes(day));
      const first = WEEKDAYS.indexOf(sorted[0]);
      const isInARow = sorted.every((day, i) => day === WEEKDAYS[first + i]);
      const names = sorted.map((day) => dayText(day, "short"));

      return isInARow && names.length > 2
        ? `${names[0]} – ${names.at(-1)}`
        : formatList(names);
    };

    const soundText = (sound: string) => getTranslatedLabel(sound, "audio");

    const strangersText = (objects: string[]) => {
      const areAll = (kind: (label: string) => boolean) =>
        objects.length > 0 && objects.every(kind);
      const isPerson = (label: string) => kindOf(label) === "people";

      return t("rule.strangers", {
        context: areAll(isPerson)
          ? "people"
          : areAll(hasPlate)
            ? "vehicles"
            : undefined,
      });
    };

    const whatText = (rule: MessageRule) => {
      const { objects, names, sounds, strangers, looks } = rule;

      if (sounds.length > FEW_SOUNDS) {
        return t("rule.sounds", { count: sounds.length });
      }

      if (sounds.length > 0) {
        return formatList(sounds.map(soundText));
      }

      // like "Car (Red, Pickup)", or only "Fox"
      const alike = looks.map(lookText).join(", ");
      const withLooks = (what: string) => (alike ? `${what} (${alike})` : what);

      if (strangers) {
        return withLooks(strangersText(objects));
      }

      if (alike && names.length === 0 && objects.length === 0) {
        return alike;
      }

      if (objects.length === PACKAGES.length && isAboutPackages(rule)) {
        return t("rule.packages");
      }

      return withLooks(
        formatList(
          names.length > 0
            ? names
            : objects.length > 0
              ? objects.map((label) => getTranslatedLabel(label))
              : [t("rule.anything")],
        ),
      );
    };

    /** To which side of its line somebody has to go, if that matters. */
    const towardsText = (rule: MessageRule) => {
      const { direction, cameras } = rule;
      const shape = shapeOf(rule);
      const camera = config?.cameras[cameras[0]];

      if (direction === "any" || shape?.kind !== "line" || !camera) {
        return null;
      }

      const { width, height } = camera.detect;
      return directionText(angleTo(direction, shape.places, width / height));
    };

    const whereText = (rule: MessageRule) => {
      const { cameras, zones } = rule;
      const where =
        cameras.length === 0
          ? t("rule.allCameras")
          : cameras.length > FEW
            ? t("rule.cameras", { count: cameras.length })
            : formatList(cameras.map(cameraText));

      switch (placeKindOf(rule)) {
        case "anywhere":
          return where;
        case "zones":
          return `${where} (${formatList(zones.map(zoneText))})`;
        case "line": {
          const direction = towardsText(rule);
          const line = direction
            ? t("rule.lineTowards", { direction })
            : t("rule.line");
          return `${where} (${line})`;
        }
        case "area":
          return `${where} (${t("rule.area")})`;
      }
    };

    const whenText = ({ start, end, days }: MessageRule) =>
      [
        days.length > 0 && days.length < 7 && daysText(days),
        start && end && `${clockText(start)} – ${clockText(end)}`,
      ]
        .filter(Boolean)
        .join(", ");

    /** All that's special about a rule, in a few words each. */
    const describe = (rule: MessageRule): string[] => {
      const what = whatText(rule);

      return [
        rule.nobody ? t("rule.nobody", { what }) : what,
        rule.only_unusual ? t("rule.unusual") : "",
        rule.stays > 0
          ? t("rule.stays", { duration: durationText(rule.stays) })
          : "",
        whereText(rule),
        whenText(rule),
      ].filter(Boolean);
    };

    /** A name for a rule, which is the title of its messages, too. */
    const suggestName = (rule: MessageRule): string => {
      const { nobody, only_unusual, stays, line, start, cameras, sounds } =
        rule;
      const what =
        sounds.length > FEW
          ? t(sounds.every(isAlarm) ? "name.alarm" : "name.sound")
          : whatText(rule);
      const direction = towardsText(rule);
      const name = nobody
        ? t("name.nobody")
        : only_unusual
          ? t("name.unusual")
          : stays > 0
            ? t("name.stays", { what })
            : line
              ? direction
                ? t("name.lineTowards", { what, direction })
                : t("name.line", { what })
              : isNight(start)
                ? t("name.night", { what })
                : what;

      return cameras.length === 1
        ? `${name} – ${cameraText(cameras[0])}`
        : name;
    };

    const issueText = (issue: RuleIssue): string => {
      switch (issue.kind) {
        case "camera_gone":
          return t("issue.cameraGone", { camera: cameraText(issue.camera) });
        case "zone_gone":
          return t("issue.zoneGone", { zone: zoneText(issue.zone) });
        case "no_detection":
          return t("issue.noDetection");
        case "not_tracked":
          return t("issue.notTracked", {
            label: getTranslatedLabel(issue.label),
          });
        case "no_packages":
          return t("issue.noPackages");
        case "no_listening":
          return t("issue.noListening");
        case "not_listened":
          return t("issue.notListened", { sound: soundText(issue.sound) });
        case "no_channel":
          return t("issue.noChannel");
        case "not_ready":
          return t("issue.notReady", { channel: channelText(issue.channel) });
        case "blocked":
          return t("issue.blocked");
      }
    };

    /** What to do before a rule can be saved. */
    const missingText = (missing: Missing): string => {
      switch (missing) {
        case "sounds":
          return t("missing.sounds");
        case "zones":
          return t("missing.zones");
        case "camera":
          return t("missing.camera");
        case "shape":
          // it's put on the picture as soon as that has loaded
          return "";
        case "time":
          return t("missing.time");
        case "channel":
          return t("missing.channel");
      }
    };

    /** Why a message doesn't get through. */
    const troubleText = (channel: Channel, trouble: MessageTrouble): string => {
      if (trouble === "missing" && channel === "push") {
        return t("trouble.noDevice");
      }

      // the others are always on the internet
      const isOwn = channel === "ntfy" || channel === "webhook";
      return trouble === "unreachable" && isOwn
        ? t("trouble.noAnswer")
        : t(`trouble.${trouble}`);
    };

    return {
      cameraText,
      soundText,
      zoneText,
      channelText,
      clockText,
      durationText,
      dayText,
      describe,
      suggestName,
      issueText,
      missingText,
      troubleText,
    };
  }, [config, directionText, i18n.language, locale, lookText, t, timeFormat]);
}

export type RuleText = ReturnType<typeof useRuleText>;

/** Whether a time begins in the evening or at night. */
function isNight(start: string): boolean {
  const hour = Number(start.slice(0, 2));
  return start !== "" && (hour >= 20 || hour < 5);
}
