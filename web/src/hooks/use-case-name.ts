import { useCallback } from "react";
import { useTranslation } from "react-i18next";
import { AUTOMATIC_CLIPS, ExportCase } from "@/types/export";

/** What the server calls the case for the clips that rules save. */
const SERVER_NAME = "Automatic clips";

/** Returns a function that names a case: in the person's language if Frigate made it. */
export function useCaseName() {
  const { t } = useTranslation(["views/exports"]);

  return useCallback(
    (exportCase: ExportCase) =>
      exportCase.id === AUTOMATIC_CLIPS && exportCase.name === SERVER_NAME
        ? t("automaticClips.name")
        : exportCase.name,
    [t],
  );
}
