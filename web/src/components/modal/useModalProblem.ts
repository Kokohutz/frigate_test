import { useTranslation } from "react-i18next";
import type { ModalProblem } from "@/types/modal";

/** What went wrong at Modal, and how to get out of it. */
export function useModalProblem(problem: ModalProblem | null): string | null {
  const { t } = useTranslation(["views/settings"]);

  switch (problem) {
    case null:
      return null;
    case "login":
      return t("modal.problem.login");
    case "offline":
      return t("modal.problem.offline");
    case "late":
      return t("modal.problem.late");
    case "unfit":
      return t("modal.problem.unfit");
    case "failed":
      return t("modal.problem.failed");
  }
}
