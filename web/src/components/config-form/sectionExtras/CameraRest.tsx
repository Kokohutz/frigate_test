import { useTranslation } from "react-i18next";
import useSWR from "swr";
import { useRestObstacle } from "@/hooks/use-rest-obstacle";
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

  const able = cameras.filter(
    ({ rest }) => !rest.obstacle || rest.only_watched,
  );
  const onlyWatched = able.filter(({ rest }) => rest.obstacle).length;
  const unable = cameras.length - able.length;
  const percent = Math.round(
    able.reduce((sum, { rest }) => sum + rest.rested_pct, 0) / able.length,
  );

  return (
    <p className="text-pretty text-sm tabular-nums text-primary-variant">
      {able.length > 0 &&
        t("cpuSaver.rest.restedAll", { percent, count: able.length })}{" "}
      {onlyWatched > 0 &&
        t("cpuSaver.rest.onlyWatched", { count: onlyWatched })}{" "}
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
  const getObstacle = useRestObstacle();

  const format = (value: number) =>
    value.toLocaleString(i18n.language, { maximumFractionDigits: 1 });
  // the number and its unit stay on the same line
  const formatSeconds = (value: number) => `${format(value)}\u00a0s`;

  const percent = Math.round(rest.rested_pct);
  const canRest = !rest.obstacle || rest.only_watched;

  return (
    <p className="max-w-prose text-pretty text-sm tabular-nums text-primary-variant">
      {rest.obstacle === "keyframes"
        ? t(
            rest.only_watched
              ? "cpuSaver.rest.obstacles.onlyWatched"
              : "cpuSaver.rest.obstacles.keyframes",
            {
              interval: formatSeconds(rest.keyframe_interval),
              delay: formatSeconds(maxDelay),
            },
          )
        : getObstacle(rest.obstacle)}{" "}
      {canRest && percent > 0
        ? rest.awake_cpu > rest.resting_cpu
          ? t("cpuSaver.rest.restedCost", {
              percent,
              resting: format(rest.resting_cpu),
              awake: format(rest.awake_cpu),
            })
          : t("cpuSaver.rest.rested", { percent })
        : !rest.obstacle && t("cpuSaver.rest.notLately")}
    </p>
  );
}
