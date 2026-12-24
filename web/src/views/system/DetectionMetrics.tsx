import { ReactNode, useEffect, useMemo } from "react";
import { Trans, useTranslation } from "react-i18next";
import { IconType } from "react-icons";
import { FaTriangleExclamation } from "react-icons/fa6";
import {
  LuHistory,
  LuMonitor,
  LuServer,
  LuSettings,
  LuSmartphone,
} from "react-icons/lu";
import { Link } from "react-router-dom";
import useSWR from "swr";
import { baseUrl } from "@/api/baseUrl";
import { CameraNameLabel } from "@/components/camera/FriendlyNameLabel";
import { MetricsCard } from "@/components/card/MetricsCard";
import TimeAgo from "@/components/dynamic/TimeAgo";
import { CameraLineGraph } from "@/components/graph/LineGraph";
import { Button } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/skeleton";
import { useCameraFriendlyName } from "@/hooks/use-camera-friendly-name";
import { useDeviceName } from "@/hooks/use-device-name";
import { PAGE_ID } from "@/lib/browser-detection/serverLink";
import { cn } from "@/lib/utils";
import { Event } from "@/types/event";
import { FrigateConfig } from "@/types/frigateConfig";
import {
  DetectionWorkers,
  FrigateStats,
  HelpingDevice,
  HelpingDeviceStatus,
  SecondLookProgress,
} from "@/types/stats";
import { getTranslatedLabel } from "@/utils/i18n";
import SecondLookCard from "./SecondLookCard";

/** Devices do the interesting part, so they get the color. */
const DEVICE_COLOR = "#5C7CFA";
const SERVER_COLOR = "#8A8F98";
const COLORS = [DEVICE_COLOR, SERVER_COLOR];

const REFRESH_INTERVAL = 2000;
const HISTORY_INTERVAL = 15_000;
const DAY = 24 * 60 * 60;
const MAX_FINDS = 12;

const PHONE_SYSTEMS = ["iOS", "Android"];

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
      <div className="grid gap-2 lg:grid-cols-2">
        <Workers isActive={isActive} />
        <MetricsCard title={t("detection.history.title")}>
          <History isActive={isActive} setLastUpdated={setLastUpdated} />
        </MetricsCard>
      </div>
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

  const deviceRate = (workers?.devices ?? []).reduce(
    (sum, { rate }) => sum + rate,
    0,
  );
  const total = (workers?.server_rate ?? 0) + deviceRate;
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
          <Split
            serverRate={workers.server_rate}
            devices={workers.devices}
            total={total}
          />
          <ul className="mt-4 flex flex-col gap-3">
            {workers.devices.map((device) => (
              <DeviceRow key={device.id} device={device} />
            ))}
            <Row
              icon={LuServer}
              color={SERVER_COLOR}
              name={t("detection.server")}
              details={Object.entries(stats?.detectors ?? {}).map(
                ([name, { inference_speed }]) =>
                  t("detection.now.detector", {
                    name,
                    time: formatTime(inference_speed),
                  }),
              )}
              rate={workers.server_rate}
            />
          </ul>
          {workers.devices.length === 0 && config && (
            <p className="mt-4 max-w-prose text-sm text-muted-foreground">
              {t(isHelpOn ? "detection.now.alone" : "detection.now.off")}
            </p>
          )}
        </>
      )}
    </MetricsCard>
  );
}

/** How much of the work is done by whom. The rows below tell the numbers. */
function Split({
  serverRate,
  devices,
  total,
}: {
  serverRate: number;
  devices: HelpingDevice[];
  total: number;
}) {
  const { t } = useTranslation(["views/system"]);
  const share = Math.round((1 - serverRate / (total || 1)) * 100);

  return (
    <>
      <div
        className="mt-3 flex h-2 gap-0.5 overflow-hidden rounded-full bg-secondary"
        aria-hidden
      >
        {total > 0 &&
          [
            ...devices.map(({ id, rate }) => ({
              id,
              rate,
              color: DEVICE_COLOR,
            })),
            { id: "server", rate: serverRate, color: SERVER_COLOR },
          ]
            .filter(({ rate }) => rate > 0)
            .map(({ id, rate, color }) => (
              <div
                key={id}
                className="min-w-1 basis-0 transition-[flex-grow] duration-200"
                style={{ flexGrow: rate, backgroundColor: color }}
              />
            ))}
      </div>
      <p className="mt-2 text-sm text-muted-foreground">
        {total === 0
          ? t("detection.now.quiet")
          : devices.length > 0
            ? t("detection.now.share", { share })
            : t("detection.now.serverOnly")}
      </p>
    </>
  );
}

function DeviceRow({ device }: { device: HelpingDevice }) {
  const { t, i18n } = useTranslation(["views/system"]);
  const deviceName = useDeviceName();
  const { browser, system } = device;
  const status = useStatus(device);

  return (
    <Row
      icon={PHONE_SYSTEMS.includes(system) ? LuSmartphone : LuMonitor}
      color={DEVICE_COLOR}
      name={
        browser && system
          ? t("detection.now.device", { browser, system })
          : t("detection.now.unknownDevice")
      }
      note={
        device.page === PAGE_ID
          ? t("detection.now.thisDevice")
          : device.user === ANONYMOUS
            ? undefined
            : device.user
      }
      details={[
        deviceName(device),
        ...(device.work_time === null
          ? []
          : [t("detection.now.each", { time: formatTime(device.work_time) })]),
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
    />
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
  const lastUpdated = updateTimes.at(-1);

  useEffect(() => {
    if (isActive && lastUpdated) {
      setLastUpdated(lastUpdated);
    }
  }, [isActive, lastUpdated, setLastUpdated]);

  const series = useMemo(
    () => [
      {
        name: t("cameras.label.devices"),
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
    ],
    [history, t],
  );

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
      dataLabels={["devices", "server"]}
      updateTimes={updateTimes}
      data={series}
      colors={COLORS}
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

function formatRate(rate: number, language: string): string {
  return rate.toLocaleString(language, {
    maximumFractionDigits: rate < 10 ? 1 : 0,
  });
}

function formatTime(milliseconds: number): string {
  return milliseconds < 10
    ? milliseconds.toFixed(1)
    : String(Math.round(milliseconds));
}
