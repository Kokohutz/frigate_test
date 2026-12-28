import { useCallback } from "react";
import { useTranslation } from "react-i18next";

/** Get a time as text, in the largest unit without a remainder. */
export function useSecondsText() {
  const { t } = useTranslation(["views/homeAssistant"]);

  return useCallback(
    (seconds: number, kind: "time" | "every" = "time") => {
      if (seconds % 3600 === 0) {
        return t(`${kind}.hours`, { count: seconds / 3600 });
      }

      return seconds % 60 === 0
        ? t(`${kind}.minutes`, { count: seconds / 60 })
        : t(`${kind}.seconds`, { count: seconds });
    },
    [t],
  );
}
