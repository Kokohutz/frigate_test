import { useCallback } from "react";
import axios from "axios";
import { useTranslation } from "react-i18next";
import { toast } from "sonner";
import useSWR from "swr";
import type { FrigateConfig } from "@/types/frigateConfig";
import { getErrorMessage } from "@/utils/errorUtil";

/** As many as the server takes. */
const MOST_SENTENCES = 30;

/** The voice, and the sentences that a single click says. Admins can change both. */
export function useSentences() {
  const { t } = useTranslation(["views/live"]);
  const { data: config, mutate } = useSWR<FrigateConfig>("config");
  const voice = config?.speaking?.voice ?? "";
  const sentences = config?.speaking?.sentences ?? [];

  const change = useCallback(
    async (changes: Partial<NonNullable<FrigateConfig["speaking"]>>) => {
      try {
        await axios.put("config/set", {
          requires_restart: 0,
          config_data: { speaking: changes },
        });
      } catch (error) {
        toast.error(
          t("remote.say.notSaved", { reason: getErrorMessage(error) }),
          { position: "top-center" },
        );
        return false;
      }

      await mutate();
      return true;
    },
    [mutate, t],
  );

  return {
    voice,
    sentences,
    isFull: sentences.length >= MOST_SENTENCES,
    change,
  };
}
