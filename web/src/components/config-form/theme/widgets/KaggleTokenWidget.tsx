// Login for Kaggle, which can be tested before it's saved
import type { WidgetProps } from "@rjsf/utils";
import axios from "axios";
import { ReactNode, useState } from "react";
import { useTranslation } from "react-i18next";
import { FaTriangleExclamation } from "react-icons/fa6";
import { LuCircleCheck, LuExternalLink } from "react-icons/lu";
import { Button } from "@/components/ui/button";
import type { ConfigFormContext } from "@/types/configForm";
import type { KaggleProblem } from "@/types/stats";
import { PasswordWidget } from "./PasswordWidget";

const TOKEN_PAGE = "https://www.kaggle.com/settings/api";

type Answer =
  | {
      success: true;
      user: string;
      /** Hours, null if Kaggle doesn't tell. */
      quota: { left: number; total: number } | null;
    }
  | { success: false; problem: KaggleProblem | "variable"; message: string };

type Test =
  | { status: "running" }
  /** The server didn't answer. */
  | { status: "failed" }
  | { status: "done"; answer: Answer };

export function KaggleTokenWidget(props: WidgetProps) {
  const { value, disabled, readonly, onChange, registry } = props;
  const { t } = useTranslation(["views/settings"]);
  const [test, setTest] = useState<Test | null>(null);
  const formContext = registry?.formContext as ConfigFormContext | undefined;
  const isLocal = formContext?.fullConfig?.local_mode ?? false;

  const run = async () => {
    setTest({ status: "running" });

    try {
      const { data } = await axios.post<Answer>("second_look/kaggle/test", {
        token: value,
      });
      setTest({ status: "done", answer: data });
    } catch {
      setTest({ status: "failed" });
    }
  };

  return (
    <div className="flex flex-col gap-2">
      <div className="flex gap-2">
        <PasswordWidget
          {...props}
          onChange={(next) => {
            // says nothing about another one
            setTest(null);
            onChange(next);
          }}
        />
        <Button
          type="button"
          className="shrink-0"
          disabled={
            !value ||
            disabled ||
            readonly ||
            isLocal ||
            test?.status === "running"
          }
          onClick={run}
        >
          {test?.status === "running"
            ? t("configForm.kaggleToken.testing")
            : t("configForm.kaggleToken.test")}
        </Button>
      </div>
      <div role="status" className="empty:hidden">
        {isLocal ? (
          <Result isGood={false}>
            {t("configForm.kaggleToken.localMode")}
          </Result>
        ) : test?.status === "failed" ? (
          <Result isGood={false}>{t("configForm.kaggleToken.failed")}</Result>
        ) : (
          test?.status === "done" && <TestResult answer={test.answer} />
        )}
      </div>
      <a
        className="self-start text-xs text-primary-variant"
        href={TOKEN_PAGE}
        target="_blank"
        rel="noopener noreferrer"
      >
        {t("configForm.kaggleToken.getToken")}
        <LuExternalLink className="ml-2 inline-flex size-3" />
      </a>
    </div>
  );
}

function TestResult({ answer }: { answer: Answer }) {
  const { t, i18n } = useTranslation(["views/settings"]);

  if (answer.success) {
    const format = (hours: number) =>
      hours.toLocaleString(i18n.language, { maximumFractionDigits: 1 });

    return (
      <Result isGood>
        {t("configForm.kaggleToken.works", { user: answer.user })}
        {answer.quota && (
          <>
            {" "}
            {t("configForm.kaggleToken.hoursLeft", {
              count: answer.quota.total,
              left: format(answer.quota.left),
              total: format(answer.quota.total),
            })}
          </>
        )}
      </Result>
    );
  }

  return (
    <Result isGood={false} details={answer.message}>
      <Problem problem={answer.problem} />
    </Result>
  );
}

function Problem({ problem }: { problem: KaggleProblem | "variable" }) {
  const { t } = useTranslation(["views/settings"]);

  switch (problem) {
    case "variable":
      return t("configForm.kaggleToken.problem.variable");
    case "login":
      return t("configForm.kaggleToken.problem.login");
    case "offline":
      return t("configForm.kaggleToken.problem.offline");
    default:
      return t("configForm.kaggleToken.problem.refused");
  }
}

function Result({
  isGood,
  details,
  children,
}: {
  isGood: boolean;
  details?: string;
  children: ReactNode;
}) {
  return (
    <div className="flex items-start gap-2 text-sm">
      {isGood ? (
        <LuCircleCheck className="mt-0.5 size-4 shrink-0 text-success" />
      ) : (
        <FaTriangleExclamation className="mt-0.5 size-4 shrink-0 text-yellow-500" />
      )}
      <div className="min-w-0">
        <p className="text-pretty">{children}</p>
        {details && (
          <p className="mt-0.5 text-xs text-muted-foreground [overflow-wrap:anywhere]">
            {details}
          </p>
        )}
      </div>
    </div>
  );
}
