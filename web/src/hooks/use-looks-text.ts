import { useMemo } from "react";
import { useTranslation } from "react-i18next";
import type { Looks } from "@/lib/looks";

/** Say what something looks like. */
export function useLooksText() {
  const { t, i18n } = useTranslation(["components/looks"]);

  return useMemo(() => {
    const lookText = (look: string) => t(`look.${look}`);

    /** Like "Red pickup", or only a part of it. Null if nothing is known. */
    const looksText = (looks: Looks | null | undefined): string | null => {
      const kind = looks?.vehicle_type ?? looks?.animal;

      if (looks?.vehicle_color && kind) {
        return t("colored", {
          color: lookText(looks.vehicle_color),
          kind: lookText(kind).toLocaleLowerCase(i18n.language),
        });
      }

      const only = looks?.vehicle_color ?? kind;
      return only ? lookText(only) : null;
    };

    return { lookText, looksText };
  }, [t, i18n.language]);
}
