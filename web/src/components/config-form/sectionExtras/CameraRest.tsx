import { useTranslation } from "react-i18next";
import useSWR from "swr";
import type { FrigateStats, RestStats } from "@/types/stats";
import { isReplayCamera } from "@/utils/cameraUtil";
import type { SectionRendererProps } from "./registry";

// stats are only pushed once a minute, which is a long wait after a change
const REFRESH_INTERVAL = 10_000;

/** Whether cameras rest while nothing moves, and if not, what keeps them from it. */
export default function CameraRest({ formContext }: SectionRendererProps) {
  const { t } = useTranslation(["views/settings"]);
  const { data: stats } = useSWR<FrigateStats>("stats", {
    refreshInterval: REFRESH_INTERVAL,
  });

  const cameraName = formContext?.cameraName;

  // goes by what is running, which the form only matches once it is saved
  const cameras = Object.values(formContext?.fullConfig?.cameras ?? {}).flatMap(
    (camera) => {
      const rest = stats?.cameras[camera.name]?.rest;
      const isShown = cameraName
        ? camera.name === cameraName
        : !isReplayCamera(camera.name);

      return rest && isShown
        ? [{ rest, maxDelay: camera.detect.cpu_saver.max_delay }]
        : [];
    },
  );

  if (cameras.length === 0) {
    return null;
  }

  if (cameraName) {
    return <CameraState {...cameras[0]} />;
  }

  const able = cameras.filter(({ rest }) => !rest.obstacle);
  const unable = cameras.length - able.length;
  const percent = Math.round(
    able.reduce((sum, { rest }) => sum + rest.rested_pct, 0) / able.length,
  );

  return (
    <p className="text-sm tabular-nums text-primary-variant">
      {able.length > 0 &&
        t("cpuSaver.rest.restedAll", { percent, count: able.length })}{" "}
      {unable > 0 && t("cpuSaver.rest.never", { count: unable })}
    </p>
  );
}

type CameraStateProps = {
  rest: RestStats;
  maxDelay: number;
};

function CameraState({ rest, maxDelay }: CameraStateProps) {
  const { t, i18n } = useTranslation(["views/settings"]);

  const format = (value: number) =>
    value.toLocaleString(i18n.language, { maximumFractionDigits: 1 });

  const getText = () => {
    switch (rest.obstacle) {
      case "autotracking":
        return t("cpuSaver.rest.obstacles.autotracking");
      case "hardware":
        return t("cpuSaver.rest.obstacles.hardware");
      case "arguments":
        return t("cpuSaver.rest.obstacles.arguments");
      case "decoder":
        return t("cpuSaver.rest.obstacles.decoder");
      case "keyframes":
        return t("cpuSaver.rest.obstacles.keyframes", {
          interval: format(rest.keyframe_interval),
          delay: format(maxDelay),
        });
      case "replay":
        return null;
    }

    const percent = Math.round(rest.rested_pct);

    if (percent === 0) {
      return t("cpuSaver.rest.notLately");
    }

    return rest.awake_cpu > rest.resting_cpu
      ? t("cpuSaver.rest.restedCost", {
          percent,
          resting: format(rest.resting_cpu),
          awake: format(rest.awake_cpu),
        })
      : t("cpuSaver.rest.rested", { percent });
  };

  return (
    <p className="max-w-prose text-pretty text-sm tabular-nums text-primary-variant">
      {getText()}
    </p>
  );
}
