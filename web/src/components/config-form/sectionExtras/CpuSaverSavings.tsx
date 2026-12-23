import { useTranslation } from "react-i18next";
import useSWR from "swr";
import type { FrigateStats } from "@/types/stats";
import { isReplayCamera } from "@/utils/cameraUtil";
import { getWorkSaved } from "@/utils/cpuSaver";
import type { SectionRendererProps } from "./registry";

// stats are only pushed once a minute, which is a long wait after a change
const REFRESH_INTERVAL = 10_000;

/** How much detection work the CPU saver is avoiding at the moment. */
export default function CpuSaverSavings({ formContext }: SectionRendererProps) {
  const { t } = useTranslation(["views/settings"]);
  const { data: stats } = useSWR<FrigateStats>("stats", {
    refreshInterval: REFRESH_INTERVAL,
  });

  const cameraName = formContext?.cameraName;

  // goes by what is running, which the form only matches once it is saved
  const active = Object.values(formContext?.fullConfig?.cameras ?? {}).filter(
    (camera) =>
      (cameraName
        ? camera.name === cameraName
        : !isReplayCamera(camera.name)) &&
      camera.enabled &&
      camera.detect.enabled &&
      camera.detect.cpu_saver.enabled,
  );

  if (!stats || active.length === 0) {
    return null;
  }

  const percent = getWorkSaved(
    active.map((camera) => stats.cameras[camera.name]),
  );

  const getText = () => {
    if (percent === undefined) {
      return t("cpuSaver.measuring");
    }

    if (percent === "idle") {
      return t("cpuSaver.idle");
    }

    return cameraName
      ? t("cpuSaver.savedCamera", { percent })
      : t("cpuSaver.savedAll", { percent, count: active.length });
  };

  return (
    <p className="text-sm tabular-nums text-primary-variant">{getText()}</p>
  );
}
