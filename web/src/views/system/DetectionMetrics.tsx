import { ReactNode, useEffect, useMemo } from "react";
import { Trans, useTranslation } from "react-i18next";
import { IconType } from "react-icons";
import { FaTriangleExclamation } from "react-icons/fa6";
import { LuHistory, LuMonitor, LuServer, LuSettings } from "react-icons/lu";
import { Link } from "react-router-dom";
import useSWR from "swr";
import { baseUrl } from "@/api/baseUrl";
import { CameraNames } from "@/components/camera/CameraNames";
import { CameraNameLabel } from "@/components/camera/FriendlyNameLabel";
import { MetricsCard } from "@/components/card/MetricsCard";
import { BlockedDetectors } from "@/components/detection/BlockedDetectors";
import { WorkSplit } from "@/components/detection/WorkSplit";
import TimeAgo from "@/components/dynamic/TimeAgo";
import { CameraLineGraph } from "@/components/graph/LineGraph";
import { Button } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/skeleton";
import { useBlockedDetectors } from "@/hooks/use-blocked-detectors";
import { useCameraFriendlyName } from "@/hooks/use-camera-friendly-name";
import {
  getDeviceIcon,
  useDeviceName,
  useDeviceTitle,
} from "@/hooks/use-device-name";
import { PAGE_ID } from "@/lib/browser-detection/serverLink";
import { cn } from "@/lib/utils";
import { Event } from "@/types/event";
import { CameraConfig, FrigateConfig } from "@/types/frigateConfig";
import {
  DetectionWorkers,
  FrigateStats,
  HelpingDevice,
  HelpingDeviceStatus,
  SecondLookProgress,
} from "@/types/stats";
import {
  DEVICE_COLOR,
  formatInferenceTime,
  formatRate,
  getRate,
  SERVER_COLOR,
} from "@/utils/detectionUtil";
import { getTranslatedLabel } from "@/utils/i18n";
import ModalCard from "./ModalCard";
import SecondLookCard from "./SecondLookCard";
import WatchingCard from "./WatchingCard";

const COLORS = [DEVICE_COLOR, SERVER_COLOR];

const REFRESH_INTERVAL = 2000;
const HISTORY_INTERVAL = 15_000;
const DAY = 24 * 60 * 60;
const MAX_FINDS = 12;

/** What the server calls everybody if nobody has to log in. */
const ANONYMOUS = "anonymous";

type DetectionMetricsProps = {
  setLastUpdated: (last: number) => void;
  isActive: boolean;
};

/** Who looks for objects in the pictures: the server or devices that show the UI. */
export default function DetectionMetrics({
  setLastUpdated,
  isActive,
}: DetectionMetricsProps) {
  const { t } = useTranslation(["views/system"]);

  return (
    <div className="scrollbar-container mt-4 flex size-full flex-col gap-2 overflow-y-auto">
      <div className="grid grid-cols-1 gap-2 lg:grid-cols-2">
        <Workers isActive={isActive} />
        <MetricsCard title={t("detection.history.title")}>
          <History isActive={isActive} setLastUpdated={setLastUpdated} />
        </MetricsCard>
      </div>
      <WatchingCard isActive={isActive} />
      <ModalCard isActive={isActive} />
      <SecondLookCard isActive={isActive} />
      <Finds isActive={isActive} />
    </div>
  );
}

function Workers({ isActive }: { isActive: boolean }) {
  const { t, i18n } = useTranslation(["views/system", "common"]);
  const { data: config } = useSWR<FrigateConfig>("config", {
    revalidateOnFocus: false,
  });
  const { data: workers, error } = useSWR<DetectionWorkers>(
    "browser_detection/devices",
    { refreshInterval: isActive ? REFRESH_INTERVAL : 0 },
  );
  const { data: stats } = useSWR<FrigateStats>("stats", {
    refreshInterval: isActive ? HISTORY_INTERVAL : 0,
    revalidateOnFocus: false,
  });

  const isBlocked = useBlockedDetectors().length > 0;
  const isOnServer = config?.browser_detection?.on_server ?? true;
  const total = workers ? getRate(workers) : 0;
  const isHelpOn = Boolean(
    config?.browser_detection?.enabled && config.browser_detection.save,
  );

  return (
    <MetricsCard
      title={t("detection.now.title")}
      action={
        <Button
          asChild
          variant="ghost"
          size="icon"
          className="-mr-1 -mt-1 size-8 shrink-0"
        >
          <Link
            to="/settings?page=systemBrowserDetection"
            aria-label={t("detection.now.settings")}
            title={t("detection.now.settings")}
          >
            <LuSettings className="size-4" />
          </Link>
        </Button>
      }
    >
      {!workers ? (
        error ? (
          <p className="text-sm text-muted-foreground">
            {t("detection.now.error")}
          </p>
        ) : (
          <Skeleton className="h-40 w-full rounded-lg" />
        )
      ) : (
        <>
          <p className="flex items-baseline gap-1.5" data-testid="total-rate">
            <span className="text-3xl font-semibold text-primary">
              {formatRate(total, i18n.language)}
            </span>
            <span className="text-sm text-muted-foreground">
              {t("detection.now.unit", { count: total === 1 ? 1 : 2 })}
            </span>
          </p>
          <WorkSplit
            serverRate={workers.server_rate}
            devices={workers.devices}
            total={total}
          />
          <ul className="mt-4 flex flex-col gap-3">
            {workers.devices.map((device) => (
              <DeviceRow
                key={device.id}
                device={device}
                followed={Object.values(config?.cameras ?? {}).filter(
                  ({ name }) => workers.cameras[name]?.device === device.id,
                )}
              />
            ))}
            {isOnServer && (
              <Row
                icon={LuServer}
                color={SERVER_COLOR}
                name={t("detection.server")}
                details={Object.entries(stats?.detectors ?? {}).map(
                  ([name, { inference_speed }]) =>
                    // it hasn't looked at anything yet
                    inference_speed === 0
                      ? name
                      : t("detection.now.detector", {
                          name,
                          time: formatInferenceTime(inference_speed),
                        }),
                )}
                rate={workers.server_rate}
              />
            )}
          </ul>
          {isBlocked ? (
            <div className="mt-4 flex max-w-prose flex-col gap-2 text-sm">
              <BlockedDetectors />
            </div>
          ) : (
            workers.devices.length === 0 &&
            config && (
              <p className="mt-4 max-w-prose text-sm text-muted-foreground">
                {isOnServer
                  ? t(isHelpOn ? "detection.now.alone" : "detection.now.off")
                  : t(
                      isHelpOn
                        ? "detection.now.aloneWithout"
                        : "detection.now.offWithout",
                    )}
              </p>
            )
          )}
        </>
      )}
    </MetricsCard>
  );
}

function DeviceRow({
  device,
  followed,
}: {
  device: HelpingDevice;
  /** Where it follows what moves for the server. */
  followed: CameraConfig[];
}) {
  const { t, i18n } = useTranslation(["views/system"]);
  const deviceName = useDeviceName();
  const deviceTitle = useDeviceTitle();
  const status = useStatus(device);

  return (
    <Row
      icon={getDeviceIcon(device)}
      color={DEVICE_COLOR}
      name={deviceTitle(device)}
      note={
        device.page === PAGE_ID
          ? t("detection.now.thisDevice")
          : device.user === ANONYMOUS
            ? undefined
            : device.user
      }
      details={[
        device.is_rented ? (device.vendor ?? "GPU") : deviceName(device),
        ...(device.work_time === null
          ? []
          : [
              t("detection.now.each", {
                time: formatInferenceTime(device.work_time),
              }),
            ]),
        ...(device.answers === 0
          ? []
          : [
              t("detection.now.answers", {
                count: device.answers,
                number: device.answers.toLocaleString(i18n.language),
              }),
            ]),
      ]}
      rate={device.rate}
      status={status?.text}
      isTrouble={status?.isTrouble}
    >
      {followed.length > 0 && (
        <Trans
          ns="views/system"
          i18nKey="detection.now.follows"
          components={{ cameras: <CameraNames cameras={followed} /> }}
        />
      )}
    </Row>
  );
}

/** What there is to say about how a device is doing. */
function useStatus({
  status,
  page,
}: {
  status: HelpingDeviceStatus;
  page: string;
}): { text: ReactNode; isTrouble: boolean } | undefined {
  const { t } = useTranslation(["views/system"]);
  // the card about it asks for updates
  const { data: secondLook } = useSWR<SecondLookProgress>("second_look");
  const job = secondLook?.active.find((job) => job.page === page);
  const camera = useCameraFriendlyName(job?.camera);
  const parts = {
    values: { camera },
    components: { camera: <span className="smart-capitalize" /> },
  };

  switch (status) {
    case "ready":
      return (
        job && {
          text: (
            <span>
              <Trans
                ns="views/system"
                i18nKey="detection.now.status.recordings"
                {...parts}
              />
            </span>
          ),
          isTrouble: false,
        }
      );
    case "measuring":
      return { text: t("detection.now.status.measuring"), isTrouble: false };
    case "watching":
      return { text: t("detection.now.status.watching"), isTrouble: false };
    case "slow":
      return job
        ? {
            text: (
              <span>
                <Trans
                  ns="views/system"
                  i18nKey="detection.now.status.busy"
                  {...parts}
                />
              </span>
            ),
            isTrouble: false,
          }
        : { text: t("detection.now.status.slow"), isTrouble: true };
    case "doubted":
      return { text: t("detection.now.status.doubted"), isTrouble: true };
    case "lost":
      return { text: t("detection.now.status.lost"), isTrouble: true };
  }
}

function Row({
  icon: Icon,
  color,
  name,
  note,
  details,
  rate,
  status,
  isTrouble = false,
  children,
}: {
  icon: IconType;
  /** What it has in the bar above. */
  color: string;
  name: string;
  note?: string;
  details: string[];
  rate: number;
  status?: ReactNode;
  isTrouble?: boolean;
  /** What else there is to say about it. */
  children?: ReactNode;
}) {
  const { t, i18n } = useTranslation(["views/system"]);

  return (
    <li className="flex gap-3 text-sm" data-testid="detection-worker">
      <Icon className="mt-0.5 size-5 shrink-0" style={{ color }} aria-hidden />
      <div className="min-w-0 flex-1">
        <p className="flex min-w-0 gap-2">
          <span className="truncate">{name}</span>
          {note && (
            <span className="max-w-[45%] shrink-0 truncate text-muted-foreground">
              {note}
            </span>
          )}
        </p>
        <p className="text-xs text-muted-foreground">{details.join(" · ")}</p>
        {status && (
          <p
            className={cn(
              "mt-0.5 flex items-start gap-1.5 text-xs",
              isTrouble ? "text-primary-variant" : "text-muted-foreground",
            )}
          >
            {isTrouble && (
              <FaTriangleExclamation
                className="mt-0.5 size-3 shrink-0 text-yellow-500"
                aria-hidden
              />
            )}
            {status}
          </p>
        )}
        {children && (
          <p className="mt-0.5 text-xs text-muted-foreground">{children}</p>
        )}
      </div>
      <span className="shrink-0 tabular-nums">
        {t("detection.now.rate", { rate: formatRate(rate, i18n.language) })}
      </span>
    </li>
  );
}

function History({
  isActive,
  setLastUpdated,
}: {
  isActive: boolean;
  setLastUpdated: (last: number) => void;
}) {
  const { t } = useTranslation(["views/system"]);
  const { data: history } = useSWR<FrigateStats[]>(
    [
      "stats/history",
      { keys: "detection_fps,device_detection_fps,service.last_updated" },
    ],
    {
      refreshInterval: isActive ? HISTORY_INTERVAL : 0,
      revalidateOnFocus: false,
    },
  );

  const updateTimes = useMemo(
    () => (history ?? []).map(({ service }) => service.last_updated),
    [history],
  );
  const { data: config } = useSWR<FrigateConfig>("config", {
    revalidateOnFocus: false,
  });
  const isModalOn = config?.modal?.enabled ?? false;
  const isOnServer = config?.browser_detection?.on_server ?? true;
  const lastUpdated = updateTimes.at(-1);

  useEffect(() => {
    if (isActive && lastUpdated) {
      setLastUpdated(lastUpdated);
    }
  }, [isActive, lastUpdated, setLastUpdated]);

  const series = useMemo(() => {
    const all = [
      {
        name: isModalOn
          ? t("cameras.label.devicesAndRented")
          : t("cameras.label.devices"),
        data: (history ?? []).map(({ device_detection_fps }, x) => ({
          x,
          y: device_detection_fps ?? 0,
        })),
      },
      {
        name: t("cameras.label.server"),
        data: (history ?? []).map(({ detection_fps }, x) => ({
          x,
          y: detection_fps,
        })),
      },
    ];
    // it may have detected until its last start
    return isOnServer || all[1].data.some(({ y }) => y > 0)
      ? all
      : all.slice(0, 1);
  }, [history, isModalOn, isOnServer, t]);

  if (!history) {
    return <Skeleton className="h-36 w-full rounded-lg" />;
  }

  if (history.length < 2) {
    return (
      <p className="text-sm text-muted-foreground">
        {t("detection.history.empty")}
      </p>
    );
  }

  return (
    <CameraLineGraph
      graphId="detection-history"
      unit="/s"
      dataLabels={[isModalOn ? "devicesAndRented" : "devices", "server"].slice(
        0,
        series.length,
      )}
      updateTimes={updateTimes}
      data={series}
      colors={COLORS.slice(0, series.length)}
      height={200}
      isActive={isActive}
    />
  );
}

/** What the server couldn't find by itself. */
function Finds({ isActive }: { isActive: boolean }) {
  const { t } = useTranslation(["views/system"]);
  const { data: config } = useSWR<FrigateConfig>("config", {
    revalidateOnFocus: false,
  });
  const days = config?.second_look?.enabled ? config.second_look.days : 1;
  // a full hour, so that this stays the same for a while
  const after = Math.floor(Date.now() / 1000 / 3600) * 3600 - days * DAY;
  const { data: events } = useSWR<Event[]>(
    config && [
      "events",
      { found_by: "device,second_look", after, limit: MAX_FINDS },
    ],
    { refreshInterval: isActive ? HISTORY_INTERVAL : 0 },
  );

  return (
    <MetricsCard
      title={t("detection.finds.title")}
      description={
        events?.length
          ? t("detection.finds.description", { count: days })
          : undefined
      }
    >
      {!events ? (
        <Skeleton className="h-24 w-full rounded-lg" />
      ) : events.length === 0 ? (
        <p className="max-w-prose text-sm text-muted-foreground">
          {t("detection.finds.empty", { count: days })}
        </p>
      ) : (
        <ul className="grid grid-cols-3 gap-2 sm:grid-cols-4 md:grid-cols-6 xl:grid-cols-8 3xl:grid-cols-12">
          {events.map((event) => (
            <Find key={event.id} event={event} />
          ))}
        </ul>
      )}
    </MetricsCard>
  );
}

function Find({ event }: { event: Event }) {
  const { t } = useTranslation(["views/system"]);
  const [Icon, foundBy] =
    event.data.found_by === "second_look"
      ? [LuHistory, t("detection.finds.secondLook")]
      : [LuMonitor, t("detection.finds.device")];

  return (
    <li>
      <Link
        to={`/explore?event_id=${event.id}`}
        className="group block rounded-lg text-xs focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-selected"
      >
        <img
          className="aspect-square w-full rounded-lg bg-black object-contain transition-opacity group-hover:opacity-80"
          src={
            event.has_snapshot
              ? // there can be others next to what was missed
                `${baseUrl}api/events/${event.id}/snapshot.jpg?crop=1&bbox=1&labels=0&height=300`
              : `${baseUrl}api/events/${event.id}/thumbnail.webp`
          }
          alt=""
          loading="lazy"
        />
        <p className="mt-1 flex items-center justify-between gap-1">
          <span className="truncate smart-capitalize">
            {getTranslatedLabel(event.label)}
          </span>
          <Icon
            className="size-3.5 shrink-0 text-muted-foreground"
            aria-label={foundBy}
            title={foundBy}
          />
        </p>
        <p className="flex gap-1 text-muted-foreground">
          <CameraNameLabel
            camera={event.camera}
            className="truncate smart-capitalize"
          />
          <TimeAgo className="shrink-0" time={event.start_time * 1000} dense />
        </p>
      </Link>
    </li>
  );
}
