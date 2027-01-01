import { useMemo } from "react";
import { useTranslation } from "react-i18next";
import useSWR from "swr";
import { getAllSoundLabels } from "@/lib/sounds";
import type { FrigateConfig } from "@/types/frigateConfig";
import { getTranslatedLabel } from "@/utils/i18n";

/** What labels are called, and the order in which people look for them. */
export function useLabelNames() {
  const { data: config } = useSWR<FrigateConfig>("config", {
    revalidateOnFocus: false,
  });
  const { language } = useTranslation().i18n;

  return useMemo(() => {
    const sounds = getAllSoundLabels(config);
    const nameOf = (label: string) =>
      getTranslatedLabel(label, sounds.has(label) ? "audio" : "object");

    return {
      nameOf,
      /** What can be seen comes first, then what can be heard. */
      sortLabels: (labels: string[]) =>
        [...labels].sort(
          (one, other) =>
            Number(sounds.has(one)) - Number(sounds.has(other)) ||
            nameOf(one).localeCompare(nameOf(other), language),
        ),
    };
  }, [config, language]);
}
