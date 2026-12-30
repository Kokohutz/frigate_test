import { useTranslation } from "react-i18next";
import { LuCheck, LuTriangleAlert } from "react-icons/lu";
import ActivityIndicator from "@/components/indicators/activity-indicator";
import type { Trial, TrialResult } from "@/types/aiProviders";

type TrialLineProps = {
  trial: Trial;
  /** Null while it runs. */
  result: TrialResult | null;
};

/** What came out of a test. */
export default function TrialLine({ trial, result }: TrialLineProps) {
  const { t, i18n } = useTranslation(["views/aiProviders"]);
  const { ability } = trial;

  if (!result) {
    return (
      <p className="flex items-center gap-2 text-sm">
        <ActivityIndicator size={16} />
        {t(`trial.${ability}.running`)}
      </p>
    );
  }

  const { works, said, detail, seconds = 0, problem } = result;
  const Icon = works ? LuCheck : LuTriangleAlert;

  return (
    <div className="flex items-start gap-2 text-pretty text-sm">
      <Icon
        aria-hidden
        className={
          works
            ? "mt-0.5 size-4 shrink-0 text-success"
            : "mt-0.5 size-4 shrink-0 text-danger"
        }
      />
      <div className="min-w-0 [overflow-wrap:anywhere]">
        <p>
          {problem
            ? t(`trial.problem.${problem}`)
            : t(`trial.${ability}.${works ? "works" : "fails"}`, {
                seconds: seconds.toLocaleString(i18n.language, {
                  maximumFractionDigits: 1,
                }),
              })}
        </p>
        {!works && said && (
          <p className="text-muted-foreground">
            {t("trial.said", { answer: said })}
          </p>
        )}
        {detail && <p className="text-muted-foreground">{detail}</p>}
      </div>
    </div>
  );
}
