import { useCallback, useEffect, useRef, useSyncExternalStore } from "react";
import { useGpuReason } from "@/hooks/use-gpu-reason";
import { showGpuHelp } from "@/lib/gpu/help";
import { GpuTrouble } from "@/lib/gpu/trouble";
import { useTranslation } from "react-i18next";
import { toast } from "sonner";
import useSWR from "swr";
import {
  getSmoothPreference,
  smoothWatch,
  setSmoothPreference,
  subscribeSmoothPreference,
} from "@/lib/smooth-video/preference";
import {
  canSmooth,
  getSmoothState,
  NO_WEBGPU,
  SmoothState,
  subscribeSmoothState,
} from "@/lib/smooth-video/smoothVideo";
import { FrigateConfig } from "@/types/frigateConfig";

/** Says why there's no smooth motion, and offers help if there is any. */
function useTroubleMessage(): (trouble: GpuTrouble) => void {
  const { t } = useTranslation(["views/live"]);
  const getReason = useGpuReason();

  return (trouble) => {
    if (trouble.reason === "lost") {
      toast.warning(t("smoothVideo.isOff"), {
        description: t("smoothVideo.lost"),
        duration: 10_000,
        position: "top-center",
      });
      return;
    }

    toast.error(t("smoothVideo.title"), {
      description:
        trouble.reason === "too-slow"
          ? t("smoothVideo.tooSlow")
          : `${getReason(trouble)} ${t("smoothVideo.staysAsItIs")}`,
      action: trouble.reason !== "too-slow" && {
        label: t("gpuHelp.open"),
        onClick: () => showGpuHelp(trouble),
      },
      // there's something to read and to press
      duration: 10_000,
      position: "top-center",
    });
  };
}

let hasToldCrash = false;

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
  const showTrouble = useTroubleMessage();
  const isPossible = canSmooth();
  const isOn =
    isPossible && (preference ?? settings?.by_default ?? false) && !!settings;

  const setIsOn = useCallback(
    (isOn: boolean) => {
      if (isOn && !canSmooth()) {
        showTrouble(NO_WEBGPU);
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
    [t, showTrouble],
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
  const { t, ready } = useTranslation(["views/live"]);
  const showTrouble = useTroubleMessage();
  const isNew = useRef(false);
  const wasOn = useRef(isOn);

  useEffect(() => {
    isNew.current = isOn && (isNew.current || !wasOn.current);
    wasOn.current = isOn;
  }, [isOn]);

  useEffect(() => {
    // the page has only just been opened, so the words may still be on their way
    if (ready && smoothWatch.hasCrashed && !hasToldCrash) {
      hasToldCrash = true;
      toast.warning(t("smoothVideo.isOff"), {
        description: t("smoothVideo.crashed"),
        duration: 15_000,
        position: "top-center",
      });
    }
  }, [t, ready]);

  useEffect(() => {
    // it's off by itself then, so everybody has to know
    const isLost = state.status === "failed" && state.failure === "lost";

    if (state.status === "failed" && (isNew.current || isLost)) {
      isNew.current = false;
      showTrouble({ reason: state.failure, message: state.message });
    }
  }, [state, showTrouble]);
}
