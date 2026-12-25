import { memo } from "react";
import { useTranslation } from "react-i18next";
import { LuFlag } from "react-icons/lu";
import { kindOf } from "@/lib/paths/kinds";
import { cn } from "@/lib/utils";
import { getTranslatedLabel } from "@/utils/i18n";
import { getIconForLabel } from "@/utils/iconUtil";
import FilterChip from "./FilterChip";
import { KIND_TEXT } from "./kindStyles";

type LabelChipsProps = {
  counts: [label: string, count: number][];
  /** Those that are shown, all of them if there are none. */
  chosen: string[];
  onChange: (chosen: string[]) => void;
  /** How many of them were unusual, whatever they are. */
  unusualCount: number;
  /** Whether only those are shown. */
  isOnlyUnusual: boolean;
  onOnlyUnusual: (isOn: boolean) => void;
};

/** What there was, to show only some of it. The colors are those of the ways. */
function LabelChips({
  counts,
  chosen,
  onChange,
  unusualCount,
  isOnlyUnusual,
  onOnlyUnusual,
}: LabelChipsProps) {
  const { t } = useTranslation(["views/paths", "views/events"]);
  // one that's chosen stays, even if there's nothing of it any more
  const labels = [
    ...counts,
    ...chosen
      .filter((label) => !counts.some(([other]) => other === label))
      .map((label) => [label, 0] as const),
  ];
  const hasLabels = counts.length > 1 || chosen.length > 0;
  const hasUnusual = unusualCount > 0 || isOnlyUnusual;

  if (!hasLabels && !hasUnusual) {
    return null;
  }

  return (
    <div
      className="flex flex-wrap gap-1"
      role="group"
      aria-label={t("labels.title")}
    >
      {hasLabels &&
        labels.map(([label, count]) => {
          const isChosen = chosen.includes(label);

          return (
            <FilterChip
              key={label}
              icon={getIconForLabel(
                label,
                "object",
                cn("size-4 shrink-0", KIND_TEXT[kindOf(label)]),
              )}
              text={getTranslatedLabel(label)}
              count={count}
              isChosen={isChosen}
              isShown={isChosen || chosen.length === 0}
              onClick={() =>
                onChange(
                  isChosen
                    ? chosen.filter((other) => other !== label)
                    : [...chosen, label],
                )
              }
            />
          );
        })}
      {hasUnusual && (
        <FilterChip
          icon={<LuFlag className="size-4 shrink-0" />}
          text={t("unusual.label", { ns: "views/events" })}
          count={unusualCount}
          isChosen={isOnlyUnusual}
          isShown
          onClick={() => onOnlyUnusual(!isOnlyUnusual)}
        />
      )}
    </div>
  );
}

export default memo(LabelChips);
