import Chip from "@/components/indicators/Chip";
import { useUnusualText } from "@/hooks/use-unusual-text";
import { UnusualReason } from "@/lib/unusual";
import { cn } from "@/lib/utils";
import { REASON_ICONS } from "./reasonIcons";

type UnusualChipProps = {
  className?: string;
  reason: UnusualReason;
  onClick?: () => void;
};

/** Says on a picture what's unusual about it. The other chips there are gray. */
export default function UnusualChip({
  className,
  reason,
  onClick,
}: UnusualChipProps) {
  const { reasonText } = useUnusualText();
  const Icon = REASON_ICONS[reason];

  return (
    <Chip
      className={cn(
        "min-w-0 gap-1 bg-white py-1 text-xs font-medium text-black",
        className,
      )}
      onClick={onClick}
    >
      <Icon className="size-3 shrink-0" />
      <span className="truncate">{reasonText(reason)}</span>
    </Chip>
  );
}
