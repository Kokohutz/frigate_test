import {
  Tooltip,
  TooltipContent,
  TooltipTrigger,
} from "@/components/ui/tooltip";
import { TooltipPortal } from "@radix-ui/react-tooltip";
import { useCurrentSounds } from "@/hooks/use-current-sounds";
import { isAlarm } from "@/lib/sounds";
import { cn } from "@/lib/utils";
import { getTranslatedLabel } from "@/utils/i18n";
import { getIconForLabel } from "@/utils/iconUtil";
import { formatList } from "@/utils/stringUtil";
import { useTranslation } from "react-i18next";

type SoundBadgeProps = {
  camera: string;
  /** Whether there's only room for icons. */
  isSmall: boolean;
};

/** Names what can be heard at a camera, as nobody sees that in the picture. */
export default function SoundBadge({ camera, isSmall }: SoundBadgeProps) {
  const { t } = useTranslation(["components/player"]);
  const current = useCurrentSounds(camera);
  // there isn't always room for all of them
  const labels = [
    ...current.filter(isAlarm),
    ...current.filter((label) => !isAlarm(label)),
  ];

  if (labels.length === 0) {
    return null;
  }

  const names = formatList(
    labels.map((label) => getTranslatedLabel(label, "audio")),
  );

  return (
    <Tooltip>
      <TooltipTrigger asChild>
        <div
          className={cn(
            "flex h-6 max-w-full items-center rounded-2xl px-2 text-xs text-white",
            // what doesn't fit goes to a second line, which nobody sees
            isSmall
              ? "flex-wrap content-start gap-x-1.5 gap-y-3 overflow-hidden py-1.5"
              : "gap-1.5",
            labels.some(isAlarm) ? "bg-red-700" : "bg-gray-600",
          )}
        >
          {labels.map((label) =>
            getIconForLabel(label, "audio", "size-3 shrink-0", label),
          )}
          <span className={isSmall ? "sr-only" : "truncate"}>{names}</span>
        </div>
      </TooltipTrigger>
      <TooltipPortal>
        <TooltipContent>{t("soundsHeard", { sounds: names })}</TooltipContent>
      </TooltipPortal>
    </Tooltip>
  );
}
