import { useCallback } from "react";
import { TFunction } from "i18next";
import { useTranslation } from "react-i18next";
import { Unusual, UnusualReason } from "@/lib/unusual";

/** Returns functions that say what's unusual, in short and as an explanation. */
export function useUnusualText() {
  const { t } = useTranslation(["views/events", "common"]);

  const reasonText = useCallback(
    (reason: UnusualReason): string => {
      switch (reason) {
        case "kind":
          return t("unusual.reason.kind");
        case "time":
          return t("unusual.reason.time");
        case "place":
          return t("unusual.reason.place");
        case "stay":
          return t("unusual.reason.stay");
      }
    },
    [t],
  );

  const whyText = useCallback(
    ({ reason, days: count, seen, usual }: Unusual): string => {
      switch (reason) {
        case "kind":
          return seen
            ? t("unusual.why.kind.once", { count })
            : t("unusual.why.kind.never", { count });
        case "time":
          return seen
            ? t("unusual.why.time.once", { count })
            : t("unusual.why.time.never", { count });
        case "place":
          return seen
            ? t("unusual.why.place.once", { count })
            : t("unusual.why.place.never", { count });
        case "stay":
          return t("unusual.why.stay", { usual: roughly(usual ?? 0, t) });
      }
    },
    [t],
  );

  return { reasonText, whyText };
}

/** Write down a time in seconds, no more exact than it is. */
function roughly(
  seconds: number,
  t: TFunction<["views/events", "common"]>,
): string {
  const minutes = Math.max(1, Math.round(seconds / 60));

  if (minutes < 90) {
    return t("time.minute", { ns: "common", count: minutes, time: minutes });
  }

  const hours = Math.round(minutes / 60);
  return t("time.hour", { ns: "common", count: hours, time: hours });
}
