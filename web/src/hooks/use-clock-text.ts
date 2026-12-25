import { useTranslation } from "react-i18next";
import useSWR from "swr";
import {
  useFormattedTimestamp,
  useTimeFormat,
  useTimezone,
} from "@/hooks/use-date-utils";
import { FrigateConfig } from "@/types/frigateConfig";

/** Writes a time of day, given in milliseconds, the way the user wants it. */
export function useClockText(time: number): string {
  const { t } = useTranslation(["common"]);
  const { data: config } = useSWR<FrigateConfig>("config", {
    revalidateOnFocus: false,
  });
  const timeFormat = useTimeFormat(config);
  const timezone = useTimezone(config);

  return useFormattedTimestamp(
    time / 1000,
    t(`time.formattedTimestampHourMinute.${timeFormat}`, { ns: "common" }),
    timezone,
  );
}
