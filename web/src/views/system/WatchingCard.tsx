import { ReactNode } from "react";
import { Trans, useTranslation } from "react-i18next";
import { IconType } from "react-icons";
import { LuMoon, LuServer, LuVideoOff } from "react-icons/lu";
import { Link } from "react-router-dom";
import useSWR from "swr";
import { CameraNameLabel } from "@/components/camera/FriendlyNameLabel";
import { MetricsCard } from "@/components/card/MetricsCard";
import { Comparison } from "@/components/tune-up/Comparison";
import { Skeleton } from "@/components/ui/skeleton";
import { getDeviceIcon, useDeviceTitle } from "@/hooks/use-device-name";
import { useRestObstacle } from "@/hooks/use-rest-obstacle";
import type { CameraConfig, FrigateConfig } from "@/types/frigateConfig";
import type {
  CameraWatching,
  DetectionWorkers,
  HelpingDevice,
} from "@/types/stats";
import { isReplayCamera } from "@/utils/cameraUtil";
import { DEVICE_COLOR, SERVER_COLOR } from "@/utils/detectionUtil";
import { formatShare } from "@/utils/tuneUp";

const REFRESH_INTERVAL = 2000;

/** Who watches each camera right now, and what the server saves by resting. */
export default function WatchingCard({ isActive }: { isActive: boolean }) {
  const { t, i18n } = useTranslation(["views/system"]);
  const { data: config } = useSWR<FrigateConfig>("config", {
    revalidateOnFocus: false,
  });
  const { data: workers, error } = useSWR<DetectionWorkers>(
    "browser_detection/devices",
    { refreshInterval: isActive ? REFRESH_INTERVAL : 0 },
  );

  if (!workers && error) {
    // what there is to say about that is above
    return null;
  }

  const cameras = Object.values(config?.cameras ?? {})
    .filter(
      ({ name }) => !isReplayCamera(name) && workers && name in workers.cameras,
    )
    .sort((a, b) => a.ui.order - b.ui.order);

  if (workers && config && cameras.length === 0) {
    return null;
  }

  return (
    <MetricsCard
      title={t("detection.watching.title")}
      description={t("detection.watching.description")}
    >
      {!workers || !config ? (
        <Skeleton className="h-40 w-full rounded-lg" />
      ) : (
        <>
          <Saved
            cameras={cameras.map(({ name }) => workers.cameras[name])}
            cores={workers.cores}
          />
          <ul className="mt-5 grid gap-x-8 gap-y-5 lg:grid-cols-2">
            {cameras.map((camera) => (
              <Camera
                key={camera.name}
                camera={camera}
                watching={workers.cameras[camera.name]}
                device={findDevice(workers, camera.name)}
                max={Math.max(
                  // so that next to nothing doesn't look like a lot
                  workers.cores ?? 1,
                  ...cameras.map(({ name }) => {
                    const { cost, awake_cost } = workers.cameras[name];
                    return Math.max(cost ?? 0, awake_cost ?? 0);
                  }),
                )}
                format={(cost) =>
                  formatShare(cost / (workers.cores ?? 1), i18n.language)
                }
              />
            ))}
          </ul>
        </>
      )}
    </MetricsCard>
  );
}

/** Gets the device that follows what moves at a camera, or that may soon. */
function findDevice(
  { cameras, devices }: DetectionWorkers,
  camera: string,
): HelpingDevice | undefined {
  const { device } = cameras[camera];
  return devices.find(({ id, tracks }) =>
    device === null ? tracks.includes(camera) : id === device,
  );
}

/** What the server saves altogether. */
function Saved({
  cameras,
  cores,
}: {
  cameras: CameraWatching[];
  cores: number | null;
}) {
  const { t, i18n } = useTranslation(["views/system"]);
  const known = cameras.flatMap(({ saves }) => (saves === null ? [] : [saves]));
  const saved = known.reduce((sum, saves) => sum + saves, 0);

  if (saved > 0 && cores) {
    return (
      <p
        className="flex flex-wrap items-baseline gap-x-1.5"
        data-testid="saved-by-resting"
      >
        <span className="text-3xl font-semibold tabular-nums text-primary">
          {formatShare(saved / cores, i18n.language)}
        </span>
        <span className="text-sm text-muted-foreground">
          {t("detection.watching.saved")}
        </span>
      </p>
    );
  }

  const isResting = cameras.some(({ state }) =>
    ["resting", "followed"].includes(state),
  );

  return (
    <p
      className="max-w-prose text-pretty text-sm text-muted-foreground"
      data-testid="saved-by-resting"
    >
      {known.length === 0
        ? t("detection.watching.measuring")
        : isResting
          ? t("detection.watching.unknown")
          : t("detection.watching.nothing")}
    </p>
  );
}

type CameraProps = {
  camera: CameraConfig;
  watching: CameraWatching;
  /** The one that follows what moves, or that may soon. */
  device?: HelpingDevice;
  /** Percent of a core that the bars stand for. */
  max: number;
  format: (cost: number) => string;
};

function Camera({ camera, watching, device, max, format }: CameraProps) {
  const { t } = useTranslation(["views/system"]);
  const { state, cost, awake_cost, saves } = watching;
  const hasSaved = awake_cost !== null && Boolean(saves);
  const [Icon, color] = getIcon(watching, device);

  return (
    <li
      className="flex min-w-0 gap-3 text-sm"
      data-testid={`watching-${camera.name}`}
    >
      <Icon className="mt-0.5 size-5 shrink-0" style={{ color }} aria-hidden />
      <div className="min-w-0 flex-1">
        <div className="flex items-baseline justify-between gap-3">
          <CameraNameLabel
            camera={camera}
            className="truncate smart-capitalize"
          />
          {state !== "off" && (
            <p className="shrink-0 tabular-nums text-muted-foreground">
              {cost === null ? (
                t("tuneUp.measuring")
              ) : hasSaved ? (
                <Trans
                  ns="views/system"
                  i18nKey="detection.watching.instead"
                  values={{ cost: format(cost), usual: format(awake_cost) }}
                  components={{ cost: <Cost /> }}
                />
              ) : (
                <Cost>{format(cost)}</Cost>
              )}
            </p>
          )}
        </div>
        {state !== "off" && (
          <Comparison
            className="my-1.5"
            before={hasSaved ? awake_cost : 0}
            now={cost ?? undefined}
            max={max}
            nowClassName="bg-[#8a8f98]"
          />
        )}
        <p className="max-w-prose text-pretty text-xs text-muted-foreground">
          <Situation camera={camera} watching={watching} device={device} />
        </p>
      </div>
    </li>
  );
}

function Cost({ children }: { children?: ReactNode }) {
  return <span className="font-medium text-primary">{children}</span>;
}

function getIcon(
  { state }: CameraWatching,
  device?: HelpingDevice,
): [IconType, string] {
  switch (state) {
    case "followed":
      return [getDeviceIcon(device), DEVICE_COLOR];
    case "resting":
      return [LuMoon, SERVER_COLOR];
    case "awake":
      return [LuServer, SERVER_COLOR];
    case "off":
      return [LuVideoOff, SERVER_COLOR];
  }
}

/** Says who watches a camera, and why. */
function Situation({
  camera,
  watching: { state, interval, reason },
  device,
}: Pick<CameraProps, "camera" | "watching" | "device">) {
  const { t, i18n } = useTranslation(["views/system"]);
  const getTitle = useDeviceTitle();
  const getObstacle = useRestObstacle();

  const checks =
    interval === null
      ? ""
      : t("detection.watching.checks", {
          count: interval,
          interval: interval.toLocaleString(i18n.language),
        });

  switch (state) {
    case "off":
      return t("detection.watching.off");
    case "resting":
      return `${t("detection.watching.resting")} ${checks}`;
    case "followed":
      return `${t("detection.watching.followed", {
        device: device ? getTitle(device) : t("detection.watching.someDevice"),
      })} ${checks}`;
  }

  if (reason === "viewer") {
    return t("detection.watching.viewer");
  }

  if (device) {
    return t("detection.watching.trial", { device: getTitle(device) });
  }

  switch (reason) {
    case null:
      return t("detection.watching.awake");
    case "movement":
      return t("detection.watching.movement");
    case "setting":
      return (
        <>
          {t("detection.watching.setting")} <SettingLink camera={camera} />
        </>
      );
    case "keyframes":
      return (
        <>
          {t("detection.watching.keyframes")} <SettingLink camera={camera} />
        </>
      );
    default:
      return `${t("detection.watching.awake")} ${getObstacle(reason) ?? ""}`;
  }
}

/** Leads to where it says more about it, and where it can be changed. */
function SettingLink({ camera }: { camera: CameraConfig }) {
  const { t } = useTranslation(["views/system"]);

  return (
    <Link
      className="text-selected underline"
      to={`/settings?page=cameraDetect&camera=${camera.name}`}
    >
      {t("detection.watching.change")}
    </Link>
  );
}
