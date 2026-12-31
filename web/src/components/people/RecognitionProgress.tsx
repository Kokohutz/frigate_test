import type { ReactNode } from "react";
import { useTranslation } from "react-i18next";
import { Link } from "react-router-dom";
import useSWR from "swr";
import { Button } from "@/components/ui/button";
import { Progress } from "@/components/ui/progress";
import { useLookers } from "@/hooks/use-recognition";
import type { FrigateConfig } from "@/types/frigateConfig";
import type { RecognitionState } from "@/types/people";

const DEVICE_SETTINGS = "/settings?page=systemBrowserDetection";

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
      <Lookers {...lookers} />
    </div>
  );
}

/** Who looks at the pictures, or why nobody does. */
function Lookers({
  isWorking,
  others,
  isAtModal,
  obstacle,
  letHelp,
  retry,
}: ReturnType<typeof useLookers>) {
  const { t, i18n } = useTranslation(["views/people", "common"]);
  const { data: config } = useSWR<FrigateConfig>("config", {
    revalidateOnFocus: false,
  });
  const names = [
    isWorking && t("recognition.lookers.device"),
    others > 0 && t("recognition.lookers.others", { count: others }),
    isAtModal && t("recognition.lookers.modal"),
  ].filter((name) => name !== false);

  if (names.length > 0) {
    const list = new Intl.ListFormat(i18n.language, { type: "conjunction" });
    return (
      <p className="text-muted-foreground">
        {t("recognition.lookers.now", { names: list.format(names) })}
      </p>
    );
  }

  switch (obstacle) {
    case "unavailable":
      return config?.browser_detection?.enabled ? (
        <Trouble text={t("recognition.obstacles.unavailable")} />
      ) : (
        <Trouble text={t("recognition.obstacles.disabled")}>
          <Button asChild size="sm">
            <Link to={DEVICE_SETTINGS}>{t("recognition.settings")}</Link>
          </Button>
        </Trouble>
      );
    case "off":
    case "battery":
    case "data":
      return (
        <Trouble text={t(`recognition.obstacles.${obstacle}`)}>
          <Button size="sm" variant="select" onClick={letHelp}>
            {t("recognition.help")}
          </Button>
        </Trouble>
      );
    case "elsewhere":
      return (
        <Trouble text={t("recognition.obstacles.elsewhere")}>
          <Button asChild size="sm">
            <Link to="/people">{t("recognition.toPeople")}</Link>
          </Button>
        </Trouble>
      );
    case "failed":
      return (
        <Trouble text={t("recognition.obstacles.failed")}>
          <Button size="sm" onClick={retry}>
            {t("button.retry", { ns: "common" })}
          </Button>
        </Trouble>
      );
    default:
      return (
        <p className="text-muted-foreground">
          {t("recognition.lookers.nobody")}
        </p>
      );
  }
}

/** What's wrong, with what helps next to it. */
function Trouble({ text, children }: { text: string; children?: ReactNode }) {
  return (
    <div className="flex flex-wrap items-center gap-x-3 gap-y-2">
      <p className="min-w-0 flex-1 basis-48 text-pretty text-muted-foreground">
        {text}
      </p>
      {children}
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
