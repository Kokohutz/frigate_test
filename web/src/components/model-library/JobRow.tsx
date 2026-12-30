import type { ReactNode } from "react";
import { useTranslation } from "react-i18next";
import ActivityIndicator from "@/components/indicators/activity-indicator";
import { Button } from "@/components/ui/button";
import { Progress } from "@/components/ui/progress";
import { toMegabytes } from "@/lib/model-library/draft";
import type { ModelJob } from "@/types/modelLibrary";
import ProblemText from "./ProblemText";

type JobRowProps = {
  job: ModelJob;
  onCancel: () => void;
  /** Null if the file isn't there anymore. */
  onRetry: (() => void) | null;
  /** What to do if the site wants a login. */
  login: ReactNode;
};

/** A model on its way here. */
export default function JobRow({ job, onCancel, onRetry, login }: JobRowProps) {
  const { t, i18n } = useTranslation(["views/modelLibrary"]);
  const size = (bytes: number) => toMegabytes(bytes, i18n.language);
  const text =
    job.step === "download"
      ? job.total
        ? t("job.downloadOf", { done: size(job.done), total: size(job.total) })
        : t("job.download", { done: size(job.done) })
      : job.step !== "failed" && job.step !== "done"
        ? t(`job.${job.step}`)
        : null;

  return (
    <li
      data-job={job.step}
      className="flex flex-col gap-2 py-4 duration-200 animate-in fade-in motion-reduce:animate-none"
    >
      <div className="flex flex-wrap items-center justify-between gap-x-4 gap-y-2">
        <h4 className="min-w-0 break-words font-medium">{job.title}</h4>
        <div className="flex gap-2">
          {job.step === "failed" && onRetry && (
            <Button size="sm" className="h-10" onClick={onRetry}>
              {t("job.again")}
            </Button>
          )}
          <Button size="sm" variant="ghost" className="h-10" onClick={onCancel}>
            {t(job.step === "failed" ? "job.dismiss" : "job.cancel")}
          </Button>
        </div>
      </div>
      {text && (
        <Running
          text={text}
          name={job.title}
          share={
            job.step === "download" && job.total ? job.done / job.total : null
          }
        />
      )}
      {job.problem && <ProblemText problem={job.problem} detail={job.detail} />}
      {job.problem === "login" && login}
    </li>
  );
}

type RunningProps = {
  text: string;
  name: string;
  /** From 0 to 1, or null if nobody knows. */
  share: number | null;
};

/** What happens right now, and how far that is. */
export function Running({ text, name, share }: RunningProps) {
  const { t } = useTranslation(["views/modelLibrary"]);

  return (
    <div className="flex flex-col gap-2">
      <p
        role="status"
        className="flex items-center gap-2 text-sm tabular-nums text-muted-foreground"
      >
        <ActivityIndicator size={16} />
        <span className="min-w-0 break-words">{text}</span>
      </p>
      {share !== null && (
        <Progress
          value={share * 100}
          aria-label={t("job.progress", { model: name })}
          className="h-1.5"
        />
      )}
    </div>
  );
}
