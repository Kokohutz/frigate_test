import { useTranslation } from "react-i18next";
import Helpers from "@/components/detection/Helpers";
import { Progress } from "@/components/ui/progress";
import { useLookers } from "@/hooks/use-recognition";
import type { RecognitionState } from "@/types/people";

type RecognitionProgressProps = {
  /** While it's turned on. */
  state: RecognitionState;
};

/** How many pictures were looked at, by whom, and what helps if nobody does that. */
export default function RecognitionProgress({
  state,
}: RecognitionProgressProps) {
  const { t } = useTranslation(["views/people"]);
  const { done, waiting } = state;
  const lookers = useLookers(state);
  const timeLeft = useDuration(lookers.speed && waiting / lookers.speed);
  const all = done + waiting;

  if (waiting === 0) {
    return (
      <p className="text-sm tabular-nums text-muted-foreground">
        {done > 0
          ? t("recognition.progress.all", { count: done })
          : t("recognition.progress.none")}
      </p>
    );
  }

  return (
    <div className="flex flex-col gap-2 text-sm">
      <p className="flex flex-wrap justify-between gap-x-4 tabular-nums">
        <span>{t("recognition.progress.some", { done, count: all })}</span>
        {timeLeft && (
          <span className="text-muted-foreground">
            {t("recognition.progress.left", { time: timeLeft })}
          </span>
        )}
      </p>
      <Progress
        className="h-1.5"
        // a bit of it, so that it looks like it has started
        value={Math.max((done / all) * 100, 1)}
        aria-label={t("recognition.progress.some", { done, count: all })}
      />
      <Helpers {...lookers} />
    </div>
  );
}

function useDuration(seconds: number | null): string | null {
  const { t } = useTranslation(["common"]);

  if (seconds === null) {
    return null;
  }

  const minutes = Math.ceil(seconds / 60);
  const hours = Math.round(minutes / 60);
  const days = Math.round(hours / 24);
  const [unit, count] =
    minutes < 90
      ? (["minute", minutes] as const)
      : hours < 36
        ? (["hour", hours] as const)
        : (["day", days] as const);

  return t(`time.${unit}`, { count, time: count });
}
