import { useTranslation } from "react-i18next";
import { adviceFor, GpuTrouble, lookAround } from "@/lib/gpu/trouble";

/** Says in a sentence why the browser doesn't calculate on the GPU. */
export function useGpuReason(): (trouble: GpuTrouble) => string {
  const { t } = useTranslation(["views/live"]);

  return (trouble) => {
    const surroundings = lookAround();
    const { gpu } = surroundings;
    const advice = adviceFor(trouble, surroundings);

    if (advice === "https" || advice === "acceleration") {
      return t(`gpuHelp.reason.${advice}`);
    }

    return trouble.reason === "no-gpu" && gpu
      ? t("gpuHelp.reason.hidden", { gpu })
      : t(`gpuHelp.reason.${trouble.reason}`);
  };
}
