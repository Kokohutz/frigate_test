import { useCallback } from "react";
import { useTranslation } from "react-i18next";
import useSWR from "swr";
import { useDateLocale } from "@/hooks/use-date-locale";
import { useTimeFormat, useTimezone } from "@/hooks/use-date-utils";
import { startOfDay } from "@/lib/paths/bins";
import { FrigateConfig } from "@/types/frigateConfig";
import { formatUnixTimestampToDateTime } from "@/utils/dateUtil";

/** How exact a time is told. A date is never "today" or "yesterday". */
export type TimePrecision = "date" | "day" | "hour" | "minute" | "second";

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

      switch (precision) {
        case "date":
          return formatDate();
        case "day":
          if (time >= startOfDay(Date.now() / 1000, timezone)) {
            return t("time.today");
          }

          return time >= startOfDay(Date.now() / 1000, timezone, -1)
            ? t("time.yesterday")
            : formatDate();
        case "hour":
          return format(t(`time.formattedTimestampHour.${timeFormat}`));
        case "minute":
          return format(t(`time.formattedTimestampHourMinute.${timeFormat}`));
        case "second":
          return format(
            t(`time.formattedTimestampHourMinuteSecond.${timeFormat}`),
          );
      }
    },
    [t, timeFormat, timezone, locale],
  );
}
