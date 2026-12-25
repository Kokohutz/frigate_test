import { useTranslation } from "react-i18next";
import { LuArrowRight } from "react-icons/lu";
import useSWR from "swr";
import { CameraNameLabel } from "@/components/camera/FriendlyNameLabel";
import { MetricsCard } from "@/components/card/MetricsCard";
import TimeAgo from "@/components/dynamic/TimeAgo";
import { Button } from "@/components/ui/button";
import { resolveCameraName } from "@/hooks/use-camera-friendly-name";
import type { FrigateConfig } from "@/types/frigateConfig";
import type { SavingDone, ServerLoad, TuneUp } from "@/types/tuneUp";
import { CameraResult, formatShare, getResults } from "@/utils/tuneUp";
import type { TuneUpActions } from "./useTuneUpActions";

type ResultsCardProps = {
  tuneUp: TuneUp;
  server: ServerLoad;
  actions: TuneUpActions;
  onRestart: () => void;
};

/** What was changed to save CPU time, and what came of it. */
export default function ResultsCard({
  tuneUp,
  server,
  actions,
  onRestart,
}: ResultsCardProps) {
  const { t } = useTranslation(["views/system", "common"]);
  const pending = tuneUp.changes.filter(({ is_pending }) => is_pending);

  return (
    <MetricsCard
      title={t("tuneUp.results.title")}
      description={t("tuneUp.results.description")}
    >
      {pending.length > 0 && (
        <div className="mb-4 flex flex-wrap items-center justify-between gap-x-4 gap-y-2 text-sm">
          <p>{t("tuneUp.results.restart", { count: pending.length })}</p>
          <Button size="sm" variant="select" onClick={onRestart}>
            {t("menu.restart", { ns: "common" })}
          </Button>
        </div>
      )}
      <ul className="flex flex-col gap-5">
        {getResults(tuneUp.changes).map((result) => (
          <Result
            key={result.camera}
            result={result}
            server={server}
            actions={actions}
          />
        ))}
      </ul>
    </MetricsCard>
  );
}

function Result({
  result: { camera, changes, before, now },
  server,
  actions,
}: {
  result: CameraResult;
  server: ServerLoad;
  actions: TuneUpActions;
}) {
  const { t, i18n } = useTranslation(["views/system"]);
  const format = (cost: number) =>
    formatShare(cost / server.cores, i18n.language);

  return (
    <li className="text-sm" data-testid={`result-${camera}`}>
      <div className="flex items-baseline justify-between gap-3">
        <CameraNameLabel
          camera={camera}
          className="truncate smart-capitalize"
        />
        <p className="flex shrink-0 items-center gap-1.5 tabular-nums">
          <span className="text-muted-foreground">{format(before)}</span>
          <LuArrowRight
            className="size-3.5 text-muted-foreground"
            aria-label={t("tuneUp.results.now")}
          />
          {typeof now === "number" ? (
            <span className="font-medium">{format(now)}</span>
          ) : (
            <span className="text-muted-foreground">
              {now === "measuring"
                ? t("tuneUp.measuring")
                : t("tuneUp.results.pending")}
            </span>
          )}
        </p>
      </div>
      <Comparison before={before} now={now} />
      <ul className="mt-1">
        {changes.map((change) => (
          <Change key={change.id} change={change} actions={actions} />
        ))}
      </ul>
    </li>
  );
}

/** What it takes now, in front of what it took before. */
function Comparison({ before, now }: Pick<CameraResult, "before" | "now">) {
  const isKnown = typeof now === "number";
  const max = Math.max(before, isKnown ? now : 0) || 1;

  return (
    <div
      className="relative my-1.5 h-2 overflow-hidden rounded-full bg-secondary"
      aria-hidden
    >
      <div
        className="absolute inset-y-0 left-0 bg-[linear-gradient(135deg,#8a8f98_12%,transparent_12%_50%,#8a8f98_50%_62%,transparent_62%)] bg-[length:6px_6px]"
        style={{ width: `${(100 * before) / max}%` }}
      />
      {isKnown && (
        <div
          className="absolute inset-y-0 left-0 rounded-full bg-selected transition-[width] duration-200 motion-reduce:transition-none"
          style={{ width: `${(100 * now) / max}%` }}
        />
      )}
    </div>
  );
}

function Change({
  change,
  actions,
}: {
  change: SavingDone;
  actions: TuneUpActions;
}) {
  const { t } = useTranslation(["views/system", "common"]);
  const { data: config } = useSWR<FrigateConfig>("config", {
    revalidateOnFocus: false,
  });
  const text = useDoneText(change);
  const undoText = t("button.undo", { ns: "common" });

  return (
    <li className="flex items-center gap-3" data-testid={`change-${change.id}`}>
      <p className="min-w-0 flex-1 text-muted-foreground">
        {text}
        {" · "}
        {change.is_pending ? (
          t("tuneUp.results.pending")
        ) : (
          <TimeAgo time={change.changed_at * 1000} dense />
        )}
      </p>
      <Button
        variant="ghost"
        size="sm"
        className="-mr-2 shrink-0"
        disabled={actions.busy.includes(change.id)}
        aria-label={`${undoText}: ${text}, ${resolveCameraName(config, change.camera)}`}
        onClick={() => actions.undo(change)}
      >
        {undoText}
      </Button>
    </li>
  );
}

function useDoneText(change: SavingDone): string {
  const { t, i18n } = useTranslation(["views/system"]);

  switch (change.kind) {
    case "saver":
      return t("tuneUp.kind.saver.done");
    case "rest":
      return t("tuneUp.kind.rest.done");
    case "delay":
      return t("tuneUp.kind.delay.done", {
        delay: change.params.new_delay.toLocaleString(i18n.language),
      });
    case "stream":
      return t("tuneUp.kind.stream.done", {
        size: `${change.params.new_width}×${change.params.new_height}`,
      });
    case "detect_fps":
      return t("tuneUp.kind.detectFps.done", { fps: change.params.new_fps });
    // these can't be changed from here
    case "keyframes":
      return t("tuneUp.kind.keyframes.title");
    case "camera_fps":
      return t("tuneUp.kind.cameraFps.title");
    case "model":
      return t("tuneUp.kind.model.title");
  }
}
