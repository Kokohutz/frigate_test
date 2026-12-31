import { useTranslation } from "react-i18next";
import type { RestObstacle } from "@/types/stats";

/**
 * Says what keeps a camera from ever resting. How often its video has a keyframe isn't a
 * part of this, since that depends on its other settings.
 */
export function useRestObstacle(): (
  obstacle: RestObstacle | null,
) => string | null {
  const { t } = useTranslation(["views/settings"]);

  return (obstacle) => {
    switch (obstacle) {
      case "autotracking":
        return t("cpuSaver.rest.obstacles.autotracking");
      case "hardware":
        return t("cpuSaver.rest.obstacles.hardware");
      case "arguments":
        return t("cpuSaver.rest.obstacles.arguments");
      case "decoder":
        return t("cpuSaver.rest.obstacles.decoder");
      default:
        return null;
    }
  };
}
