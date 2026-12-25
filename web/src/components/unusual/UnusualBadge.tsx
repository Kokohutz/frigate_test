import {
  Tooltip,
  TooltipContent,
  TooltipTrigger,
} from "@/components/ui/tooltip";
import { useHabits } from "@/hooks/use-habits";
import { useUnusualText } from "@/hooks/use-unusual-text";
import { UnusualObject, unusualOf } from "@/lib/unusual";
import { REASON_ICONS } from "./reasonIcons";
import UnusualReasons from "./UnusualReasons";

type UnusualBadgeProps = {
  /** Everything in the picture that was found to be unusual. */
  objects: UnusualObject[];
};

/** Says on a small picture that something's unusual, and explains it on hover. */
export default function UnusualBadge({ objects }: UnusualBadgeProps) {
  const { reasonText } = useUnusualText();
  const { normal } = useHabits();
  const unusual = unusualOf(objects, normal);

  if (unusual.length === 0) {
    return null;
  }

  const Icon = REASON_ICONS[unusual[0].reason];

  return (
    <Tooltip>
      <TooltipTrigger asChild>
        <div
          className="rounded-full bg-white p-1.5 text-black"
          role="img"
          aria-label={reasonText(unusual[0].reason)}
        >
          <Icon className="size-3" />
        </div>
      </TooltipTrigger>
      <TooltipContent>
        <UnusualReasons unusual={unusual} />
      </TooltipContent>
    </Tooltip>
  );
}
