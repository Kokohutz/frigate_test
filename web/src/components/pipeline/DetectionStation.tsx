import { useTranslation } from "react-i18next";
import {
  LuCloud,
  LuMonitorSmartphone,
  LuScanSearch,
  LuServer,
} from "react-icons/lu";
import type { IconType } from "react-icons";
import { BlockedDetectors } from "@/components/detection/BlockedDetectors";
import { WorkSplit } from "@/components/detection/WorkSplit";
import { Skeleton } from "@/components/ui/skeleton";
import { resolveCameraName } from "@/hooks/use-camera-friendly-name";
import type { CameraConfig, FrigateConfig } from "@/types/frigateConfig";
import type { DetectionWorkers, FrigateStats } from "@/types/stats";
import {
  DEVICE_COLOR,
  formatInferenceTime,
  formatRate,
  getRate,
  SERVER_COLOR,
} from "@/utils/detectionUtil";
import { getTranslatedLabel } from "@/utils/i18n";
import { getIconForLabel } from "@/utils/iconUtil";
import { capitalizeAll } from "@/utils/stringUtil";
import Station, { Fact, LeftOut, Trouble } from "./Station";

/** The status bar warns from there on, too. */
const TOO_MANY_SKIPPED = 5;
/** Right after a start, everything takes longer. */
const START_TIME = 120;

/** With more kinds of objects, the others are only counted. */
const MOST_LABELS = 8;

type DetectionStationProps = {
  config?: FrigateConfig;
  /** Those whose pictures are searched. */
  cameras: CameraConfig[];
  /** Those that are on, but only recorded or watched. */
  others: CameraConfig[];
  workers?: DetectionWorkers;
  hasFailed: boolean;
  stats?: FrigateStats;
};

/** Who looks for people and other objects in the pictures. */
export default function DetectionStation({
  config,
  cameras,
  others,
  workers,
  hasFailed,
  stats,
}: DetectionStationProps) {
  const { t, i18n } = useTranslation(["views/pipeline", "views/system"]);
  const isOnServer = config?.browser_detection?.on_server ?? true;
  const rented = workers?.devices.find(({ is_rented }) => is_rented);
  const devices = workers?.devices.filter(({ is_rented }) => !is_rented) ?? [];

  return (
    <Station
      area="detection"
      icon={LuScanSearch}
      title={t("detection.title")}
      to="/system#detection"
      settings={{
        to: "/settings?page=systemDetectorsAndModel",
        text: t("detection.settings"),
      }}
    >
      {cameras.length === 0 && others.length > 0 ? (
        <p className="text-pretty text-muted-foreground">
          {t("detection.off")}
        </p>
      ) : !workers ? (
        hasFailed ? (
          <Trouble>{t("failed")}</Trouble>
        ) : (
          <Skeleton className="h-32 w-full rounded-lg" />
        )
      ) : (
        <>
          <div>
            <Fact
              value={formatRate(getRate(workers), i18n.language)}
              unit={t("detection.now.unit", {
                ns: "views/system",
                count: getRate(workers) === 1 ? 1 : 2,
              })}
            />
            <WorkSplit
              serverRate={workers.server_rate}
              devices={workers.devices}
              total={getRate(workers)}
            />
          </div>
          <ul className="flex flex-col gap-2">
            {isOnServer && (
              <Worker
                icon={LuServer}
                color={SERVER_COLOR}
                name={t("detection.server", { ns: "views/system" })}
                detail={Object.values(stats?.detectors ?? {})
                  // one that hasn't looked at anything yet doesn't take 0 ms
                  .filter(({ inference_speed }) => inference_speed > 0)
                  .map(({ inference_speed }) =>
                    t("detection.now.each", {
                      ns: "views/system",
                      time: formatInferenceTime(inference_speed),
                    }),
                  )
                  .join(" · ")}
                rate={workers.server_rate}
              />
            )}
            {devices.length > 0 && (
              <Worker
                icon={LuMonitorSmartphone}
                color={DEVICE_COLOR}
                name={t("detection.devices", { count: devices.length })}
                rate={devices.reduce((sum, { rate }) => sum + rate, 0)}
              />
            )}
            {rented && (
              <Worker
                icon={LuCloud}
                color={DEVICE_COLOR}
                name={t("detection.now.rented", { ns: "views/system" })}
                rate={rented.rate}
              />
            )}
          </ul>
          {!isOnServer && workers.devices.length === 0 && (
            <p className="text-pretty text-muted-foreground">
              {t("detection.now.aloneWithout", { ns: "views/system" })}
            </p>
          )}
          <BlockedDetectors />
          <Skipped config={config} stats={stats} />
          <Labels cameras={cameras} />
          <LeftOut name={t("detection.missing")} cameras={others} />
        </>
      )}
    </Station>
  );
}

type WorkerProps = {
  icon: IconType;
  /** What it has in the bar above. */
  color: string;
  name: string;
  detail?: string;
  rate: number;
};

function Worker({ icon: Icon, color, name, detail, rate }: WorkerProps) {
  const { t, i18n } = useTranslation(["views/system"]);

  return (
    <li className="flex items-start gap-2.5">
      <Icon aria-hidden className="mt-0.5 size-4 shrink-0" style={{ color }} />
      <span className="min-w-0 flex-1">
        {name}
        {detail && (
          <span className="block text-xs text-muted-foreground">{detail}</span>
        )}
      </span>
      <span className="shrink-0 tabular-nums">
        {t("detection.now.rate", { rate: formatRate(rate, i18n.language) })}
      </span>
    </li>
  );
}

/** What is looked for in the pictures of all cameras together. */
function Labels({ cameras }: Pick<DetectionStationProps, "cameras">) {
  const { t } = useTranslation(["views/pipeline"]);
  const labels = [...new Set(cameras.flatMap(({ objects }) => objects.track))]
    .map((label) => ({ label, name: getTranslatedLabel(label) }))
    .sort((a, b) => a.name.localeCompare(b.name));

  if (labels.length === 0) {
    return null;
  }

  return (
    <div className="flex flex-col gap-2">
      <h3 className="text-xs text-muted-foreground">{t("detection.finds")}</h3>
      <ul className="flex flex-wrap gap-x-4 gap-y-1.5">
        {labels.slice(0, MOST_LABELS).map(({ label, name }) => (
          <li key={label} className="flex items-center gap-1.5">
            {getIconForLabel(
              label,
              "object",
              "size-4 shrink-0 text-muted-foreground",
            )}
            <span className="smart-capitalize">{name}</span>
          </li>
        ))}
        {labels.length > MOST_LABELS && (
          <li className="text-muted-foreground">
            +{labels.length - MOST_LABELS}
          </li>
        )}
      </ul>
    </div>
  );
}

type SkippedProps = Pick<DetectionStationProps, "config" | "stats">;

/** Says so if there's more to do than the server can manage. */
function Skipped({ config, stats }: SkippedProps) {
  const { t } = useTranslation(["views/system", "views/pipeline"]);
  const [worst] = Object.entries(stats?.cameras ?? {})
    .filter(([name]) => config?.cameras[name]?.enabled)
    .sort(([, a], [, b]) => b.skipped_pct - a.skipped_pct);

  if (
    !stats ||
    stats.service.uptime < START_TIME ||
    !worst ||
    worst[1].skipped_pct < TOO_MANY_SKIPPED
  ) {
    return null;
  }

  const [name, { skipped_pct }] = worst;
  return (
    <Trouble
      action={{
        to: "/system#tuneUp",
        text: t("detection.saveCpu", { ns: "views/pipeline" }),
      }}
    >
      {t("stats.cameraSkippedDetections", {
        camera: capitalizeAll(resolveCameraName(config, name)),
        pct: skipped_pct,
      })}
      .
    </Trouble>
  );
}
