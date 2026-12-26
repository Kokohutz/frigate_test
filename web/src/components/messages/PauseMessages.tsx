import { useState } from "react";
import { isMobile } from "react-device-detect";
import { useTranslation } from "react-i18next";
import { LuPause } from "react-icons/lu";
import { toast } from "sonner";
import { Button } from "@/components/ui/button";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import type { Messages } from "@/hooks/use-messages";
import { useTimeText } from "@/hooks/use-time-text";
import { startOfDay } from "@/lib/paths/bins";
import type { MessagesStatus } from "@/types/messages";
import { getErrorMessage } from "@/utils/errorUtil";

const HOUR = 3600;

/** When most people are up again. */
const MORNING = 8 * HOUR;

/** Before that, the next morning is still the same day. */
const EARLY = 5 * HOUR;

/** Until when there can be a pause, in seconds since 1970. */
function getChoices(timezone?: string) {
  const now = Date.now() / 1000;
  const isTomorrow = now - startOfDay(now, timezone) >= EARLY;
  return {
    hour: now + HOUR,
    hours: now + 4 * HOUR,
    morning: startOfDay(now, timezone, isTomorrow ? 1 : 0) + MORNING,
    isTomorrow,
  };
}

type PauseButtonProps = {
  timezone?: string;
  pause: Messages["pause"];
};

/** Sends nothing for a while, for example during a party. */
export function PauseButton({ timezone, pause }: PauseButtonProps) {
  const { t } = useTranslation(["views/messages"]);
  const timeText = useTimeText();
  const [choices, setChoices] = useState(() => getChoices(timezone));

  const start = (until: number | null) =>
    pause(true, until).catch((error) =>
      toast.error(t("saveFailed", { error: getErrorMessage(error) })),
    );

  return (
    <DropdownMenu
      onOpenChange={(isOpen) => isOpen && setChoices(getChoices(timezone))}
    >
      <DropdownMenuTrigger asChild>
        <Button className="gap-2" variant="outline" size="sm">
          <LuPause aria-hidden className="size-4" />
          {t("pause.button")}
        </Button>
      </DropdownMenuTrigger>
      <DropdownMenuContent align={isMobile ? "start" : "end"}>
        <DropdownMenuItem
          className="cursor-pointer py-2"
          onSelect={() => start(choices.hour)}
        >
          {t("pause.hour")}
        </DropdownMenuItem>
        <DropdownMenuItem
          className="cursor-pointer py-2"
          onSelect={() => start(choices.hours)}
        >
          {t("pause.hours")}
        </DropdownMenuItem>
        <DropdownMenuItem
          className="cursor-pointer py-2"
          onSelect={() => start(choices.morning)}
        >
          {choices.isTomorrow
            ? t("pause.tomorrow", { time: timeText(choices.morning, "minute") })
            : t("pause.morning", { time: timeText(choices.morning, "minute") })}
        </DropdownMenuItem>
        <DropdownMenuItem
          className="cursor-pointer py-2"
          onSelect={() => start(null)}
        >
          {t("pause.forever")}
        </DropdownMenuItem>
      </DropdownMenuContent>
    </DropdownMenu>
  );
}

type PausedProps = {
  status: MessagesStatus;
  /** Whether there would be messages about problems. */
  hasProblems: boolean;
  pause: Messages["pause"];
};

/** Nobody should wonder for days why nothing comes. */
export function Paused({
  status: { paused_until: until },
  hasProblems,
  pause,
}: PausedProps) {
  const { t } = useTranslation(["views/messages"]);
  const timeText = useTimeText();
  const [isBusy, setIsBusy] = useState(false);

  const resume = () => {
    setIsBusy(true);
    pause(false)
      .catch((error) =>
        toast.error(t("saveFailed", { error: getErrorMessage(error) })),
      )
      .finally(() => setIsBusy(false));
  };

  return (
    <div
      role="status"
      className="flex flex-wrap items-center gap-x-4 gap-y-3 rounded-lg border border-border p-4 text-sm"
    >
      <LuPause aria-hidden className="size-5 shrink-0" />
      <div className="min-w-48 flex-1">
        <p className="text-pretty font-medium">
          {until === null
            ? t("pause.isPaused")
            : t("pause.isPausedUntil", {
                time: timeText(until, "moment"),
              })}
        </p>
        <p className="text-pretty text-muted-foreground">
          {hasProblems ? t("pause.exceptProblems") : t("pause.notLater")}
        </p>
      </div>
      <Button variant="select" size="sm" disabled={isBusy} onClick={resume}>
        {t("pause.resume")}
      </Button>
    </div>
  );
}
