import { useTranslation } from "react-i18next";
import { LuTriangleAlert } from "react-icons/lu";
import { Link } from "react-router-dom";
import type { ModelProblem } from "@/types/modelLibrary";

type ProblemTextProps = {
  problem: ModelProblem;
  /** What a site or a program says about it, in English. */
  detail?: string;
};

/** What went wrong, and what to do about it. */
export default function ProblemText({ problem, detail }: ProblemTextProps) {
  const { t } = useTranslation(["views/modelLibrary"]);

  return (
    <div role="alert" className="flex gap-2 text-sm">
      <LuTriangleAlert
        aria-hidden
        className="mt-0.5 size-4 shrink-0 text-orange-500"
      />
      <div className="flex min-w-0 flex-col items-start gap-1">
        <p className="text-pretty">{t(`problem.${problem}`)}</p>
        {detail && (
          <p className="max-w-full break-words text-muted-foreground">
            {detail}
          </p>
        )}
        {problem === "no_converter" && (
          <Link to="/settings?page=systemModal" className="underline">
            {t("details.setUpModal")}
          </Link>
        )}
      </div>
    </div>
  );
}
