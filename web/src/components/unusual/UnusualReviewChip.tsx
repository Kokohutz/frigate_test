import {
  Tooltip,
  TooltipContent,
  TooltipTrigger,
} from "@/components/ui/tooltip";
import { useHabits } from "@/hooks/use-habits";
import { unusualIn } from "@/lib/unusual";
import { ReviewSegment } from "@/types/review";
import UnusualChip from "./UnusualChip";
import UnusualReasons from "./UnusualReasons";

type UnusualReviewChipProps = {
  className?: string;
  review: ReviewSegment;
  onClick: () => void;
  onHover: (isHovering: boolean) => void;
};

/** Says on a review item's picture what's unusual about it, and explains it on hover. */
export default function UnusualReviewChip({
  className,
  review,
  onClick,
  onHover,
}: UnusualReviewChipProps) {
  const { normal } = useHabits();
  const unusual = unusualIn(review, normal);

  if (unusual.length == 0) {
    return null;
  }

  return (
    <Tooltip>
      <div
        className="flex min-w-0"
        onMouseEnter={() => onHover(true)}
        onMouseLeave={() => onHover(false)}
      >
        <TooltipTrigger asChild>
          <div className="min-w-0 pb-1">
            <UnusualChip
              className={className}
              reason={unusual[0].reason}
              onClick={onClick}
            />
          </div>
        </TooltipTrigger>
      </div>
      <TooltipContent>
        <UnusualReasons unusual={unusual} />
      </TooltipContent>
    </Tooltip>
  );
}
