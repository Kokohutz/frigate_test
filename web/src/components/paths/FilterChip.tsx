import { ReactNode } from "react";
import { useTranslation } from "react-i18next";
import { cn } from "@/lib/utils";

type FilterChipProps = {
  icon: ReactNode;
  text: string;
  count: number;
  isChosen: boolean;
  /** Whether it's shown, too, if it's not chosen. */
  isShown: boolean;
  onClick: () => void;
};

/** One of several things that can be shown alone. */
export default function FilterChip({
  icon,
  text,
  count,
  isChosen,
  isShown,
  onClick,
}: FilterChipProps) {
  const { i18n } = useTranslation();

  return (
    <button
      className={cn(
        "flex h-9 shrink-0 items-center gap-2 rounded-md px-3 text-sm transition-colors",
        "focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-ring",
        isChosen
          ? "bg-secondary text-primary"
          : "text-muted-foreground hover:bg-secondary/60",
        isShown && "text-primary",
      )}
      aria-pressed={isChosen}
      onClick={onClick}
    >
      {icon}
      <span className="whitespace-nowrap smart-capitalize">{text}</span>
      <span className="tabular-nums text-muted-foreground">
        {count.toLocaleString(i18n.language)}
      </span>
    </button>
  );
}
