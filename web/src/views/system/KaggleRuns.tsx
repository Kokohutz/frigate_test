import axios from "axios";
import { ReactNode, useState } from "react";
import { Trans, useTranslation } from "react-i18next";
import { FaTriangleExclamation } from "react-icons/fa6";
import { LuCloud } from "react-icons/lu";
import { Link } from "react-router-dom";
import { toast } from "sonner";
import useSWR, { useSWRConfig } from "swr";
import { Button } from "@/components/ui/button";
import { useFormattedTimestamp, useTimeFormat } from "@/hooks/use-date-utils";
import { cn } from "@/lib/utils";
import { FrigateConfig } from "@/types/frigateConfig";
import { KaggleState, KaggleStep } from "@/types/stats";

const SETTINGS = "/settings?page=systemSecondLook";
const PHONE_VERIFICATION = "https://www.kaggle.com/settings";
const STEPS: KaggleStep[] = ["upload", "wait", "look", "save"];
const MB = 1024 * 1024;

type Run = NonNullable<KaggleState["run"]>;
type Report = NonNullable<KaggleState["report"]>;

/** What a large model at Kaggle does for the second look, mostly at night. */
export default function KaggleRuns({ state }: { state: KaggleState }) {
  const { t } = useTranslation(["views/system"]);
  const { data: config } = useSWR<FrigateConfig>("config", {
    revalidateOnFocus: false,
  });
  const isLocal = config?.local_mode ?? false;
  const { run, report, next_start: nextStart } = state;
  // it goes on after that, but until then nothing can be deleted
  const datasets = isLocal && run?.dataset ? [run.dataset] : state.leftovers;

  if (isLocal && !state.enabled && datasets.length === 0) {
    return null;
  }

  return (
    <section className="flex flex-col gap-3 border-t border-secondary pt-4">
      <div className="flex items-start gap-3">
        <LuCloud
          className="mt-0.5 size-5 shrink-0 text-muted-foreground"
          aria-hidden
        />
        <div className="min-w-0 flex-1 text-sm">
          <h4>{t("detection.kaggle.title")}</h4>
          <p className="text-pretty text-muted-foreground" role="status">
            {!state.enabled ? (
              t("detection.kaggle.hint")
            ) : isLocal ? (
              t("detection.kaggle.localMode")
            ) : !state.is_ready ? (
              t("detection.kaggle.noToken")
            ) : state.is_stopping ? (
              t("detection.kaggle.stopping")
            ) : run ? (
              <>
                <Doing run={run} />{" "}
                <Trans
                  ns="views/system"
                  i18nKey="detection.kaggle.since"
                  components={{ time: <Time time={run.started_at} isShort /> }}
                />
                {run.script && run.step === "look" && (
                  <>
                    {" "}
                    <OutsideLink
                      to={`https://www.kaggle.com/code/${run.script}`}
                    >
                      {t("detection.kaggle.watch")}
                    </OutsideLink>
                  </>
                )}
              </>
            ) : state.is_starting ? (
              t("detection.kaggle.starting")
            ) : (
              nextStart !== null && (
                <Trans
                  ns="views/system"
                  i18nKey="detection.kaggle.next"
                  components={{ time: <Time time={nextStart} isShort /> }}
                />
              )
            )}
          </p>
        </div>
        <Action state={state} isLocal={isLocal} />
      </div>
      {run && !isLocal && <Steps run={run} />}
      {report && !run && state.enabled && <LastRun report={report} />}
      <Leftovers className="ml-8" datasets={datasets} isLocal={isLocal} />
    </section>
  );
}

function Action({ state, isLocal }: { state: KaggleState; isLocal: boolean }) {
  const { t } = useTranslation(["views/system"]);
  const { mutate } = useSWRConfig();
  const [isSending, setIsSending] = useState(false);

  if (isLocal) {
    return null;
  }

  if (!state.is_ready) {
    return (
      <Button asChild size="sm" className="shrink-0">
        <Link to={SETTINGS}>{t("detection.kaggle.setUp")}</Link>
      </Button>
    );
  }

  const isRunning = state.run !== null;
  const send = async () => {
    setIsSending(true);

    try {
      await axios.post(`second_look/kaggle/${isRunning ? "stop" : "start"}`);
    } catch (e) {
      toast.error(
        (axios.isAxiosError(e) && e.response?.data?.message) ||
          t("detection.secondLook.error"),
        { position: "top-center" },
      );
    }

    await mutate("second_look");
    setIsSending(false);
  };

  return (
    <Button
      size="sm"
      className="shrink-0"
      disabled={isSending || state.is_starting || state.is_stopping}
      onClick={send}
    >
      {isRunning
        ? t("detection.kaggle.stop")
        : state.report?.problem
          ? t("detection.kaggle.again")
          : t("detection.kaggle.start")}
    </Button>
  );
}

/** What's going on in a run. */
function Doing({ run }: { run: Run }) {
  const { t, i18n } = useTranslation(["views/system"]);
  const format = (count: number) => count.toLocaleString(i18n.language);
  const recordings = t("detection.kaggle.recordings", {
    count: run.recordings,
    number: format(run.recordings),
  });

  switch (run.step) {
    case "upload":
      if (run.recordings === 0) {
        return t("detection.kaggle.doing.choose");
      }

      return t("detection.kaggle.doing.upload", {
        recordings,
        size: format(Math.round(run.size / MB)),
        max: format(Math.round(run.max_size / MB)),
      });
    case "wait":
      return t("detection.kaggle.doing.wait");
    case "look":
      return t("detection.kaggle.doing.look", {
        recordings,
        count: run.pictures,
        pictures: format(run.pictures),
      });
    case "save":
      return t("detection.kaggle.doing.save");
  }
}

function Steps({ run }: { run: Run }) {
  const { t } = useTranslation(["views/system"]);
  const current = STEPS.indexOf(run.step);
  const names: Record<KaggleStep, string> = {
    upload: t("detection.kaggle.step.upload"),
    wait: t("detection.kaggle.step.wait"),
    look: t("detection.kaggle.step.look"),
    save: t("detection.kaggle.step.save"),
  };

  return (
    <ol className="ml-8 grid grid-cols-4 gap-1 text-xs">
      {STEPS.map((step, index) => (
        <li
          key={step}
          aria-current={index === current ? "step" : undefined}
          className={cn(
            "min-w-0",
            index > current && "text-muted-foreground",
            index === current && "font-medium",
          )}
        >
          <div className="mb-1.5 h-1 overflow-hidden rounded-full bg-secondary">
            <div
              className={cn(
                "h-full rounded-full bg-selected transition-[width] duration-200",
                // nobody knows how far these are
                index === current &&
                  step !== "upload" &&
                  "motion-safe:animate-pulse",
              )}
              style={{
                width:
                  index > current
                    ? 0
                    : index === current && step === "upload"
                      ? `${(run.size / (run.max_size || 1)) * 100}%`
                      : "100%",
              }}
            />
          </div>
          <span className="block truncate">{names[step]}</span>
        </li>
      ))}
    </ol>
  );
}

function LastRun({ report }: { report: Report }) {
  const { t, i18n } = useTranslation(["views/system", "common"]);
  const format = (count: number) => count.toLocaleString(i18n.language);
  const minutes = Math.ceil(report.gpu_time / 60);
  const recordings = t("detection.kaggle.recordings", {
    count: report.recordings,
    number: format(report.recordings),
  });
  const problem = useProblem(report);

  return (
    <div className="flex items-start gap-3 text-sm">
      {problem ? (
        <FaTriangleExclamation
          className="mx-0.5 mt-1 size-4 shrink-0 text-yellow-500"
          aria-hidden
        />
      ) : (
        <span className="w-5 shrink-0" />
      )}
      <div className="min-w-0 flex-1 text-muted-foreground">
        <p className="text-pretty">
          <Time time={report.finished_at} />
          {": "}
          {problem ? (
            <span className="text-primary-variant">{problem}</span>
          ) : report.was_stopped ? (
            t("detection.kaggle.report.stopped")
          ) : report.recordings === 0 ? (
            t("detection.kaggle.report.nothing")
          ) : (
            <span className="text-primary-variant">
              {report.found > 0
                ? t("detection.kaggle.report.found", {
                    recordings,
                    count: report.found,
                    found: format(report.found),
                  })
                : t("detection.kaggle.report.foundNothing", { recordings })}
            </span>
          )}
          {!problem && minutes > 0 && (
            <>
              {" "}
              {t("detection.kaggle.report.time", {
                time: t("time.minute", {
                  ns: "common",
                  count: minutes,
                  time: minutes,
                }),
              })}
            </>
          )}
        </p>
        {problem && report.message && (
          <p className="mt-0.5 text-xs [overflow-wrap:anywhere]">
            {report.message}
          </p>
        )}
      </div>
    </div>
  );
}

/** What went wrong, and how to get out of it. */
function useProblem({ problem }: Report): ReactNode {
  const { t } = useTranslation(["views/system"]);

  switch (problem) {
    case null:
      return null;
    case "login":
      return (
        <Trans
          ns="views/system"
          i18nKey="detection.kaggle.problem.login"
          components={{
            settings: (
              <Link className="text-selected underline" to={SETTINGS} />
            ),
          }}
        />
      );
    case "unverified":
      return (
        <Trans
          ns="views/system"
          i18nKey="detection.kaggle.problem.unverified"
          components={{ page: <OutsideLink to={PHONE_VERIFICATION} /> }}
        />
      );
    case "offline":
      return t("detection.kaggle.problem.offline");
    case "quota":
      return t("detection.kaggle.problem.quota");
    case "refused":
      return t("detection.kaggle.problem.refused");
    case "failed":
      return t("detection.kaggle.problem.failed");
    case "unfit":
      return t("detection.kaggle.problem.unfit");
    case "late":
      return t("detection.kaggle.problem.late");
  }
}

type LeftoversProps = {
  className?: string;
  datasets: string[];
  isLocal?: boolean;
};

/** Everybody should know about pictures of theirs that are still somewhere else. */
export function Leftovers({
  className,
  datasets,
  isLocal = false,
}: LeftoversProps) {
  const components = { datasets: <DatasetLinks datasets={datasets} /> };

  if (datasets.length === 0) {
    return null;
  }

  return (
    <p className={cn("text-pretty text-sm text-muted-foreground", className)}>
      {isLocal ? (
        <Trans
          ns="views/system"
          i18nKey="detection.kaggle.leftoversInLocalMode"
          count={datasets.length}
          components={components}
        />
      ) : (
        <Trans
          ns="views/system"
          i18nKey="detection.kaggle.leftovers"
          count={datasets.length}
          components={components}
        />
      )}
    </p>
  );
}

function DatasetLinks({ datasets }: { datasets: string[] }) {
  const { i18n } = useTranslation();

  return new Intl.ListFormat(i18n.language)
    .formatToParts(datasets)
    .map(({ type, value }, index) =>
      type === "element" ? (
        <OutsideLink
          key={index}
          to={`https://www.kaggle.com/datasets/${value}`}
        >
          {value.split("/")[1]}
        </OutsideLink>
      ) : (
        value
      ),
    );
}

function OutsideLink({ to, children }: { to: string; children?: ReactNode }) {
  return (
    <a
      className="text-selected underline [overflow-wrap:anywhere]"
      href={to}
      target="_blank"
      rel="noopener noreferrer"
    >
      {children}
    </a>
  );
}

function Time({ time, isShort = false }: { time: number; isShort?: boolean }) {
  const { t } = useTranslation(["common"]);
  const { data: config } = useSWR<FrigateConfig>("config", {
    revalidateOnFocus: false,
  });
  const is24Hours = useTimeFormat(config) === "24hour";
  const text = useFormattedTimestamp(
    time,
    isShort
      ? is24Hours
        ? t("time.formattedTimestampHourMinute.24hour")
        : t("time.formattedTimestampHourMinute.12hour")
      : is24Hours
        ? t("time.formattedTimestampMonthDayHourMinute.24hour")
        : t("time.formattedTimestampMonthDayHourMinute.12hour"),
    config?.ui.timezone,
  );

  return (
    <time
      className="whitespace-nowrap tabular-nums"
      dateTime={new Date(time * 1000).toISOString()}
    >
      {text}
    </time>
  );
}
