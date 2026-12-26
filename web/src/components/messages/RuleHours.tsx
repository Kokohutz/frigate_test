import { useId, useRef } from "react";
import { useTranslation } from "react-i18next";
import ToggleChips from "@/components/input/ToggleChips";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { useUserPersistence } from "@/hooks/use-user-persistence";
import type { RuleText } from "@/hooks/use-rule-text";
import { type MessageRule, WEEKDAYS } from "@/types/messages";

type Hours = Pick<MessageRule, "start" | "end" | "days">;

const NIGHT = { start: "22:00", end: "06:00" };

type RuleHoursProps = {
  hours: Hours;
  onChange: (changes: Partial<Hours>) => void;
  /** Whether there has to be a time, as something should happen until it ends. */
  isNeeded: boolean;
  text: RuleText;
};

/** The time of the day and the days when a rule applies. */
export default function RuleHours({
  hours: { start, end, days },
  onChange,
  isNeeded,
  text,
}: RuleHoursProps) {
  const { t } = useTranslation(["views/messages"]);
  const id = useId();
  const [weekStartsOn] = useUserPersistence<number>("weekStartsOn", 0);
  // it comes back if somebody changes their mind
  const last = useRef(start && end ? { start, end } : NIGHT);
  const hasTime = isNeeded || Boolean(start || end);
  const isSame = Boolean(start) && start === end;

  // Sunday is the first one there
  const first = ((weekStartsOn ?? 0) + 6) % 7;
  const week = [...WEEKDAYS.slice(first), ...WEEKDAYS.slice(0, first)];

  return (
    <div className="flex flex-col gap-4">
      {!isNeeded && (
        <ToggleChips
          label={t("hours.title")}
          options={[
            { value: "always", text: t("hours.always") },
            { value: "between", text: t("hours.between") },
          ]}
          chosen={[hasTime ? "between" : "always"]}
          onChange={([value]) => {
            if (value === "always") {
              last.current = {
                start: start || NIGHT.start,
                end: end || NIGHT.end,
              };
              onChange({ start: "", end: "" });
            } else {
              onChange(last.current);
            }
          }}
          isSingle
        />
      )}
      {hasTime && (
        <div className="flex flex-wrap items-end gap-x-3 gap-y-2">
          <div className="flex flex-col gap-1.5">
            <Label htmlFor={`${id}-start`}>{t("hours.from")}</Label>
            <Input
              id={`${id}-start`}
              type="time"
              className="w-32"
              value={start}
              onChange={(event) => onChange({ start: event.target.value })}
            />
          </div>
          <div className="flex flex-col gap-1.5">
            <Label htmlFor={`${id}-end`}>{t("hours.until")}</Label>
            <Input
              id={`${id}-end`}
              type="time"
              className="w-32"
              value={end}
              aria-invalid={isSame}
              aria-describedby={isSame ? `${id}-same` : undefined}
              onChange={(event) => onChange({ end: event.target.value })}
            />
          </div>
          {isSame && (
            <p id={`${id}-same`} className="w-full text-sm text-danger">
              {t("hours.same")}
            </p>
          )}
        </div>
      )}
      <div className="flex flex-col gap-2">
        <ToggleChips
          // all of them side by side wherever their names fit at all
          className="max-w-sm gap-1 *:min-w-fit *:max-w-14 *:flex-1 *:basis-0 *:px-0"
          label={t("hours.days")}
          options={week.map((day) => ({
            value: day,
            text: text.dayText(day, "short"),
          }))}
          // none of them would never be the time, so it means all of them
          chosen={days.length > 0 ? days : [...WEEKDAYS]}
          onChange={(chosen) =>
            chosen.length > 0 &&
            onChange({
              days:
                chosen.length === WEEKDAYS.length
                  ? []
                  : WEEKDAYS.filter((day) => chosen.includes(day)),
            })
          }
        />
        {days.length > 0 && start > end && end && (
          <p className="text-pretty text-sm text-muted-foreground">
            {t("hours.overnight")}
          </p>
        )}
      </div>
    </div>
  );
}
