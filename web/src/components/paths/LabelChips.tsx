import { memo } from "react";
import { useTranslation } from "react-i18next";
import { kindOf } from "@/lib/paths/kinds";
import { cn } from "@/lib/utils";
import { getTranslatedLabel } from "@/utils/i18n";
import { getIconForLabel } from "@/utils/iconUtil";
import { KIND_TEXT } from "./kindStyles";

type LabelChipsProps = {
  counts: [label: string, count: number][];
  /** Those that are shown, all of them if there are none. */
  chosen: string[];
  onChange: (chosen: string[]) => void;
};

/** What there was, to show only some of it. The colors are those of the ways. */
function LabelChips({ counts, chosen, onChange }: LabelChipsProps) {
  const { t, i18n } = useTranslation(["views/paths"]);
  // one that's chosen stays, even if there's nothing of it any more
  const labels = [
    ...counts,
    ...chosen
      .filter((label) => !counts.some(([other]) => other === label))
      .map((label) => [label, 0] as const),
  ];

  return (
    <div
      className="flex flex-wrap gap-1"
      role="group"
      aria-label={t("labels.title")}
    >
      {labels.map(([label, count]) => {
        const isChosen = chosen.includes(label);

        return (
          <button
            key={label}
            className={cn(
              "flex h-9 shrink-0 items-center gap-2 rounded-md px-3 text-sm transition-colors",
              "focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-ring",
              isChosen
                ? "bg-secondary text-primary"
                : "text-muted-foreground hover:bg-secondary/60",
              chosen.length === 0 && "text-primary",
            )}
            aria-pressed={isChosen}
            onClick={() =>
              onChange(
                isChosen
                  ? chosen.filter((other) => other !== label)
                  : [...chosen, label],
              )
            }
          >
            {getIconForLabel(
              label,
              "object",
              cn("size-4 shrink-0", KIND_TEXT[kindOf(label)]),
            )}
            <span className="whitespace-nowrap smart-capitalize">
              {getTranslatedLabel(label)}
            </span>
            <span className="tabular-nums text-muted-foreground">
              {count.toLocaleString(i18n.language)}
            </span>
          </button>
        );
      })}
    </div>
  );
}

export default memo(LabelChips);
