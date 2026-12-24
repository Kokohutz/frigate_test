// Hour Widget - picks an hour of the day, shown like all other times
import type { WidgetProps } from "@rjsf/utils";
import { useMemo } from "react";
import { useTranslation } from "react-i18next";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import { useDateLocale } from "@/hooks/use-date-locale";
import { useTimeFormat } from "@/hooks/use-date-utils";
import type { ConfigFormContext } from "@/types/configForm";
import { formatUnixTimestampToDateTime } from "@/utils/dateUtil";
import { getSizedFieldClassName } from "../utils";

const HOUR = 60 * 60;

export function HourWidget({
  id,
  value,
  disabled,
  readonly,
  onChange,
  options,
  registry,
}: WidgetProps) {
  const { t } = useTranslation(["common"]);
  const locale = useDateLocale();
  const formContext = registry?.formContext as ConfigFormContext | undefined;
  const format =
    useTimeFormat(formContext?.fullConfig) === "24hour"
      ? t("time.formattedTimestampHourMinute.24hour")
      : t("time.formattedTimestampHourMinute.12hour");
  const hours = useMemo(
    () =>
      Array.from({ length: 24 }, (_, hour) =>
        formatUnixTimestampToDateTime(hour * HOUR, {
          timezone: "UTC",
          date_format: format,
          locale,
        }),
      ),
    [format, locale],
  );

  return (
    <Select
      value={String(value ?? "")}
      onValueChange={(hour) => onChange(Number(hour))}
      disabled={disabled || readonly}
    >
      <SelectTrigger id={id} className={getSizedFieldClassName(options, "xs")}>
        <SelectValue />
      </SelectTrigger>
      <SelectContent>
        {hours.map((text, hour) => (
          <SelectItem key={hour} value={String(hour)}>
            {text}
          </SelectItem>
        ))}
      </SelectContent>
    </Select>
  );
}
