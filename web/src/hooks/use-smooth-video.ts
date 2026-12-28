import { useCallback, useEffect, useRef, useSyncExternalStore } from "react";
import { useTranslation } from "react-i18next";
import { toast } from "sonner";
import useSWR from "swr";
import {
  getSmoothPreference,
  setSmoothPreference,
  subscribeSmoothPreference,
} from "@/lib/smooth-video/preference";
import {
  canSmooth,
  getSmoothState,
  SmoothState,
  subscribeSmoothState,
} from "@/lib/smooth-video/smoothVideo";
import { FrigateConfig } from "@/types/frigateConfig";

/** Whether and how this device makes videos smooth. */
export function useSmoothVideo() {
  const { t } = useTranslation(["views/live"]);
  const { data: config } = useSWR<FrigateConfig>("config", {
    revalidateOnFocus: false,
  });
  const preference = useSyncExternalStore(
    subscribeSmoothPreference,
    getSmoothPreference,
  );
  const state = useSyncExternalStore(subscribeSmoothState, getSmoothState);
  const settings = config?.smooth_video;
  const isPossible = canSmooth();
  const isOn =
    isPossible && (preference ?? settings?.by_default ?? false) && !!settings;

  const setIsOn = useCallback(
    (isOn: boolean) => {
      if (isOn && !canSmooth()) {
        toast.error(t("smoothVideo.title"), {
          description: window.isSecureContext
            ? t("smoothVideo.failed.no-gpu")
            : t("smoothVideo.failed.no-https"),
          position: "top-center",
        });
        return;
      }

      setSmoothPreference(isOn);

      if (isOn) {
        toast.info(t("smoothVideo.isOn"), {
          description: t("smoothVideo.isComputed"),
          position: "top-center",
        });
      }
    },
    [t],
  );

  return {
    /** Whether to show a switch for it. */
    isOffered: settings?.enabled ?? false,
    isOn: isOn && settings.enabled,
    setIsOn,
    state,
  };
}

/** Says why it doesn't work, but only to those who have just turned it on. */
export function useSmoothTrouble(state: SmoothState, isOn: boolean) {
  const { t } = useTranslation(["views/live"]);
  const isNew = useRef(false);
  const wasOn = useRef(isOn);

  useEffect(() => {
    isNew.current = isOn && (isNew.current || !wasOn.current);
    wasOn.current = isOn;
  }, [isOn]);

  const failure = state.status === "failed" ? state.failure : null;

  useEffect(() => {
    if (failure && isNew.current) {
      isNew.current = false;
      toast.error(t("smoothVideo.title"), {
        description: t(`smoothVideo.failed.${failure}`),
        position: "top-center",
      });
    }
  }, [failure, t]);
}
