import { useCallback } from "react";
import { useTranslation } from "react-i18next";
import axios from "axios";
import { toast } from "sonner";
import useSWR from "swr";
import type { Box } from "@/lib/browser-detection/boxes";
import { maskAtFootOf } from "@/lib/browser-detection/filter";
import { FrigateConfig } from "@/types/frigateConfig";
import { getTranslatedLabel } from "@/utils/i18n";

/** How long there's time to change one's mind. */
const UNDO_TIME = 10_000;

/**
 * Tells everything that detects objects that there's nothing of a kind in some place.
 *
 * It's an object mask like those that can be drawn in the settings, so it can be
 * changed and removed there.
 *
 * @returns Resolves to whether that has worked
 */
export function useIgnorePlace(camera: string) {
  const { t } = useTranslation(["views/live", "common"]);
  const { mutate: updateConfig } = useSWR<FrigateConfig>("config", {
    revalidateOnFocus: false,
  });

  return useCallback(
    async (label: string, box: Box): Promise<boolean> => {
      const id = `not_${label}_${Date.now().toString(36)}`.replace(/\W/g, "_");
      const put = async (mask: object | null) => {
        try {
          await axios.put("config/set", {
            requires_restart: 0,
            update_topic: `config/cameras/${camera}/objects`,
            config_data: {
              cameras: {
                [camera]: {
                  objects: { filters: { [label]: { mask: { [id]: mask } } } },
                },
              },
            },
          });
          await updateConfig();
          return true;
        } catch {
          toast.error(t("deviceDetection.object.ignoreFailed"), {
            position: "top-center",
          });
          return false;
        }
      };
      const name = getTranslatedLabel(label);
      const isDone = await put({
        friendly_name: t("deviceDetection.object.ignoredPlace", { name }),
        enabled: true,
        coordinates: maskAtFootOf(box),
      });

      if (isDone) {
        toast.success(t("deviceDetection.object.ignored"), {
          position: "top-center",
          description: t("deviceDetection.object.ignoredDescription"),
          duration: UNDO_TIME,
          action: {
            label: t("button.undo", { ns: "common" }),
            onClick: () => void put(null),
          },
        });
      }

      return isDone;
    },
    [camera, t, updateConfig],
  );
}
