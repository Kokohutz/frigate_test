import { useCallback } from "react";
import { useTranslation } from "react-i18next";
import useSWR from "swr";
import { useDateLocale } from "@/hooks/use-date-locale";
import { useTimeFormat, useTimezone } from "@/hooks/use-date-utils";
import { startOfDay } from "@/lib/paths/bins";
import { FrigateConfig } from "@/types/frigateConfig";
import { formatUnixTimestampToDateTime } from "@/utils/dateUtil";

/**
 * How exact a time is told. A date is never "today" or "yesterday". A moment is
 * a time to the minute, with the date if it isn't today's.
 */
export type TimePrecision =
  "date" | "day" | "moment" | "hour" | "minute" | "second";

/** Without the year, dates that are longer ago than this could be misread. */
const WITH_YEAR = 300 * 24 * 60 * 60;

/** Returns a function that writes many times down, in seconds since 1970. */
export function useTimeText() {
  const { t } = useTranslation(["common"]);
  const { data: config } = useSWR<FrigateConfig>("config", {
    revalidateOnFocus: false,
  });
  const timeFormat = useTimeFormat(config);
  const timezone = useTimezone(config);
  const locale = useDateLocale();

  return useCallback(
    (time: number, precision: TimePrecision): string => {
      const format = (date_format: string) =>
        formatUnixTimestampToDateTime(time, { timezone, date_format, locale });
      const formatDate = () =>
        format(
          Date.now() / 1000 - time > WITH_YEAR
            ? t(`time.formattedTimestampMonthDayYear.${timeFormat}`)
            : t("time.formattedTimestampMonthDay"),
        );
      const formatMinute = () =>
        format(t(`time.formattedTimestampHourMinute.${timeFormat}`));
      const isOnDay = (days: number) =>
        time >= startOfDay(Date.now() / 1000, timezone, days) &&
        time < startOfDay(Date.now() / 1000, timezone, days + 1);

      switch (precision) {
        case "date":
          return formatDate();
        case "day":
          if (isOnDay(0)) {
            return t("time.today");
          }

          return isOnDay(-1) ? t("time.yesterday") : formatDate();
        case "moment":
          return isOnDay(0)
            ? formatMinute()
            : `${formatDate()}, ${formatMinute()}`;
        case "hour":
          return format(t(`time.formattedTimestampHour.${timeFormat}`));
        case "minute":
          return formatMinute();
        case "second":
          return format(
            t(`time.formattedTimestampHourMinuteSecond.${timeFormat}`),
          );
      }
    },
    [t, timeFormat, timezone, locale],
  );
}
