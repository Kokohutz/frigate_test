import { useHabits } from "@/hooks/use-habits";
import { useUnusualText } from "@/hooks/use-unusual-text";
import { unusualIn } from "@/lib/unusual";
import { cn } from "@/lib/utils";
import { ReviewSegment } from "@/types/review";
import { REASON_ICONS } from "./reasonIcons";

type UnusualLabelProps = { className?: string; review: ReviewSegment };

/** Says in a list what's unusual about a review item. */
export default function UnusualLabel({ className, review }: UnusualLabelProps) {
  const { reasonText } = useUnusualText();
  const { normal } = useHabits();
  const [first] = unusualIn(review, normal);

  if (!first) {
    return null;
  }

  const Icon = REASON_ICONS[first.reason];

  return (
    <div
      className={cn(
        "flex min-w-0 items-center gap-1.5 text-xs text-primary",
        className,
      )}
    >
      <Icon className="size-3 shrink-0" />
      <span className="truncate">{reasonText(first.reason)}</span>
    </div>
  );
}
