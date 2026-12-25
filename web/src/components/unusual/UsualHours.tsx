import { PointerEvent, useState } from "react";
import { useTranslation } from "react-i18next";
import useSWR from "swr";
import { useTimezone } from "@/hooks/use-date-utils";
import { Habit } from "@/hooks/use-habits";
import { useTimeText } from "@/hooks/use-time-text";
import { startOfDay } from "@/lib/paths/bins";
import {
  daysKnown,
  hoursOfDay,
  levelOf,
  LEVELS,
  UsualHour,
} from "@/lib/usual-hours";
import { cn } from "@/lib/utils";
import { FrigateConfig } from "@/types/frigateConfig";
import { getUTCOffset } from "@/utils/dateUtil";
import { getTranslatedLabel } from "@/utils/i18n";
import { getIconForLabel } from "@/utils/iconUtil";

const HOUR = 3600;
const DAY = 24 * HOUR;
/** The hours that are named below, and where these are. */
const TICKS = [0, 6, 12, 18];

/** An empty box: nothing is known about that hour yet. */
const UNKNOWN_STYLE = "ring-1 ring-inset ring-input";

/** From "never" to "every day". */
const LEVEL_STYLES = [
  "bg-secondary",
  "bg-selected/30",
  "bg-selected/50",
  "bg-selected/75",
  "bg-selected",
];

type UsualHoursProps = {
  /** What's known about each kind of objects. */
  objects: Record<string, Habit>;
  daysNeeded: number;
};

/** Shows at which hours of the day there usually is something, for each kind of it. */
export default function UsualHours({ objects, daysNeeded }: UsualHoursProps) {
  const { t } = useTranslation(["views/settings"]);
  const { data: config } = useSWR<FrigateConfig>("config", {
    revalidateOnFocus: false,
  });
  const timezone = useTimezone(config);
  const timeText = useTimeText();
  const [pointed, setPointed] = useState<{
    kind: string;
    hour: UsualHour;
  } | null>(null);

  const now = Date.now() / 1000;
  const offset = getUTCOffset(new Date(), timezone);
  const precision = offset % 60 === 0 ? "hour" : "minute";

  const hourText = ({ utc, watched, seen }: UsualHour) => {
    const start = Math.floor(now / DAY) * DAY + utc * HOUR;
    const times = {
      start: timeText(start, precision),
      end: timeText(start + HOUR, precision),
    };

    return watched > 0
      ? t("usualActivity.hour.known", { ...times, seen, count: watched })
      : t("usualActivity.hour.unknown", times);
  };

  return (
    <div className="flex flex-col gap-3">
      {Object.entries(objects).map(([kind, habit]) => {
        const hours = hoursOfDay(habit, offset);
        const days = daysKnown(habit);

        // between two hours as well
        const point = ({ currentTarget, clientX }: PointerEvent) => {
          const { left, width } = currentTarget.getBoundingClientRect();
          const index = Math.floor(((clientX - left) / width) * hours.length);
          const hour = hours[Math.min(hours.length - 1, Math.max(0, index))];
          setPointed({ kind, hour });
        };

        return (
          <div key={kind} className="flex flex-col gap-1.5">
            <div className="flex items-center gap-2 text-sm">
              {getIconForLabel(kind, "object", "size-4 shrink-0 text-primary")}
              <span className="truncate text-primary smart-capitalize">
                {getTranslatedLabel(kind)}
              </span>
              <span className="ml-auto shrink-0 text-xs tabular-nums text-muted-foreground">
                {days < daysNeeded
                  ? t("usualActivity.learning", { days, count: daysNeeded })
                  : t("usualActivity.known", { count: days })}
              </span>
            </div>
            <ol
              className="grid touch-pan-y grid-cols-[repeat(24,minmax(0,1fr))] gap-0.5"
              aria-label={getTranslatedLabel(kind)}
              onPointerDown={point}
              onPointerMove={point}
              // a finger leaves right after every tap
              onPointerLeave={({ pointerType }) =>
                pointerType === "mouse" && setPointed(null)
              }
            >
              {hours.map((hour) => {
                const level = levelOf(hour);
                return (
                  <li
                    key={hour.utc}
                    className={cn(
                      "h-6 rounded-sm",
                      level === null ? UNKNOWN_STYLE : LEVEL_STYLES[level],
                      pointed?.kind === kind &&
                        pointed.hour.utc === hour.utc &&
                        "ring-2 ring-primary",
                    )}
                  >
                    <span className="sr-only">{hourText(hour)}</span>
                  </li>
                );
              })}
            </ol>
          </div>
        );
      })}
      <div
        className="relative -mt-1.5 h-4 text-xs tabular-nums text-muted-foreground"
        aria-hidden
      >
        {TICKS.map((tick) => (
          <span
            key={tick}
            className={cn("absolute", tick > 0 && "-translate-x-1/2")}
            // the first hour may start at half past midnight
            style={{
              left: `${Math.max(0, tick / 24 - (((offset % 60) + 60) % 60) / 1440) * 100}%`,
            }}
          >
            {timeText(startOfDay(now, timezone) + tick * HOUR, "hour")}
          </span>
        ))}
      </div>
      <div
        className="flex min-h-9 flex-wrap items-center justify-between gap-x-6 gap-y-1 text-xs text-muted-foreground"
        aria-hidden
      >
        <span className="tabular-nums">
          {pointed ? hourText(pointed.hour) : t("usualActivity.hour.hint")}
        </span>
        <span className="flex items-center gap-0.5">
          <span className="mr-1">{t("usualActivity.hour.never")}</span>
          {Array.from({ length: LEVELS + 1 }, (_, level) => (
            <span
              key={level}
              className={cn("size-3 rounded-sm", LEVEL_STYLES[level])}
            />
          ))}
          <span className="ml-1">{t("usualActivity.hour.always")}</span>
        </span>
      </div>
    </div>
  );
}
