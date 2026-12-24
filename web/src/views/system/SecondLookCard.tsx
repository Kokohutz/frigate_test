import {
  ReactNode,
  useEffect,
  useMemo,
  useRef,
  useState,
  useSyncExternalStore,
} from "react";
import { isDesktop } from "react-device-detect";
import { Trans, useTranslation } from "react-i18next";
import { IconType } from "react-icons";
import {
  LuBatteryLow,
  LuBatteryMedium,
  LuChartNoAxesColumnIncreasing,
  LuCheckCheck,
  LuCirclePause,
  LuCpu,
  LuHardDrive,
  LuServerOff,
  LuSettings,
  LuVideoOff,
} from "react-icons/lu";
import { Link } from "react-router-dom";
import useSWR from "swr";
import { CameraNameLabel } from "@/components/camera/FriendlyNameLabel";
import { MetricsCard } from "@/components/card/MetricsCard";
import ActivityIndicator from "@/components/indicators/activity-indicator";
import { Button } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/skeleton";
import { resolveCameraName } from "@/hooks/use-camera-friendly-name";
import { useFormattedTimestamp, useTimeFormat } from "@/hooks/use-date-utils";
import { useDeviceDetection } from "@/hooks/use-device-detection";
import { ThisDeviceIcon } from "@/hooks/use-device-name";
import { useServerHelp } from "@/hooks/use-server-help";
import {
  isOnBattery,
  subscribeDevicePreference,
} from "@/lib/browser-detection/devicePreference";
import { detectionEngine } from "@/lib/browser-detection/engine";
import { createObjectFilter } from "@/lib/browser-detection/filter";
import { secondLook, SeenPicture } from "@/lib/browser-detection/secondLook";
import { cn } from "@/lib/utils";
import { CameraConfig, FrigateConfig } from "@/types/frigateConfig";
import { SecondLookProgress } from "@/types/stats";
import { getIconForLabel } from "@/utils/iconUtil";
import { getTranslatedLabel } from "@/utils/i18n";
import KaggleRuns, { Leftovers } from "./KaggleRuns";

const REFRESH_INTERVAL = 5000;

const SETTINGS = "/settings?page=systemSecondLook";
const DEVICE_SETTINGS = "/settings?page=systemBrowserDetection";
const RECORDING_SETTINGS = "/settings?page=globalRecording";

type SecondLookCardProps = {
  isActive: boolean;
};

/** How far the second look at recordings has got, and who works on it. */
export default function SecondLookCard({ isActive }: SecondLookCardProps) {
  const { t } = useTranslation(["views/system"]);
  const { data: progress, error } = useSWR<SecondLookProgress>("second_look", {
    refreshInterval: isActive ? REFRESH_INTERVAL : 0,
  });

  return (
    <MetricsCard
      title={t("detection.secondLook.title")}
      description={
        progress?.enabled
          ? t("detection.secondLook.description", { count: progress.days })
          : undefined
      }
      action={
        <Button
          asChild
          variant="ghost"
          size="icon"
          className="-mr-1 -mt-1 size-8 shrink-0"
        >
          <Link
            to={SETTINGS}
            aria-label={t("detection.secondLook.settings")}
            title={t("detection.secondLook.settings")}
          >
            <LuSettings className="size-4" />
          </Link>
        </Button>
      }
    >
      {!progress ? (
        error ? (
          <p className="text-sm text-muted-foreground">
            {t("detection.secondLook.error")}
          </p>
        ) : (
          <Skeleton className="h-64 w-full rounded-lg" />
        )
      ) : !progress.enabled ? (
        <div className="flex max-w-prose flex-col gap-3 text-sm text-muted-foreground">
          <p>{t("detection.secondLook.disabled")}</p>
          <Leftovers datasets={progress.kaggle.leftovers} />
        </div>
      ) : Object.keys(progress.cameras).length === 0 ? (
        <div className="flex flex-col gap-4">
          <div className="flex max-w-prose flex-col items-start gap-3 text-sm text-muted-foreground">
            <p>{t("detection.secondLook.nothing")}</p>
            <Button asChild size="sm" variant="select">
              <Link to={RECORDING_SETTINGS}>
                {t("detection.secondLook.recordingSettings")}
              </Link>
            </Button>
          </div>
          <KaggleRuns state={progress.kaggle} />
        </div>
      ) : (
        <div className="grid gap-x-6 gap-y-4 lg:grid-cols-[minmax(0,2fr)_minmax(0,3fr)]">
          <ThisDevice progress={progress} />
          <div className="flex min-w-0 flex-col gap-4">
            <Coverage progress={progress} />
            <KaggleRuns state={progress.kaggle} />
          </div>
        </div>
      )}
    </MetricsCard>
  );
}

function countLeft({ cameras }: SecondLookProgress): number {
  return Object.values(cameras).reduce(
    (sum, { done, total }) => sum + total - done,
    0,
  );
}

/** What this device is looking at, or why it doesn't. */
function ThisDevice({ progress }: { progress: SecondLookProgress }) {
  const { t } = useTranslation(["views/system"]);
  const state = useSyncExternalStore(secondLook.subscribe, secondLook.getState);
  const { detection } = useDeviceDetection();
  const { isWantedForRecordings } = useServerHelp();
  const [isHurrying, setIsHurrying] = useState(false);
  const left = countLeft(progress);
  const message = useMessage(progress.devices_enabled, left, isHurrying, () =>
    setIsHurrying(true),
  );
  const timeLeft = useTimeLeft(
    state.status === "looking" && state.speed ? left / state.speed : null,
  );
  const isAllowed =
    detection.status !== "off" && detection.status !== "unavailable";

  useEffect(() => {
    if (isHurrying && isAllowed) {
      return secondLook.request("full");
    }
  }, [isHurrying, isAllowed]);

  return (
    <Screen message={message}>
      <div className="mt-2 flex min-h-9 flex-wrap items-center gap-x-4 gap-y-2 text-sm">
        <Button
          variant={isHurrying ? "default" : "select"}
          size="sm"
          onClick={() => setIsHurrying(!isHurrying)}
        >
          {!isHurrying
            ? t("detection.secondLook.start")
            : isWantedForRecordings
              ? t("detection.secondLook.slower")
              : t("detection.secondLook.stop")}
        </Button>
        <p className="min-w-0 flex-1 basis-56 text-pretty text-muted-foreground">
          {state.status !== "looking"
            ? t("detection.secondLook.pace.loading")
            : isHurrying
              ? t("detection.secondLook.pace.full")
              : t("detection.secondLook.pace.spare")}{" "}
          {timeLeft && <span className="text-primary-variant">{timeLeft}</span>}
        </p>
      </div>
    </Screen>
  );
}

function useTimeLeft(seconds: number | null): string | null {
  const { t } = useTranslation(["views/system", "common"]);

  if (seconds === null) {
    return null;
  }

  const minutes = Math.ceil(seconds / 60);
  const hours = Math.round(minutes / 60);
  const days = Math.round(hours / 24);
  const time =
    minutes < 90
      ? t("time.minute", { ns: "common", count: minutes, time: minutes })
      : hours < 36
        ? t("time.hour", { ns: "common", count: hours, time: hours })
        : t("time.day", { ns: "common", count: days, time: days });

  return t("detection.secondLook.left", { time });
}

type Message = {
  icon: IconType;
  text: string;
  /** What helps, if anything does. */
  action?: { text: string; run: () => void };
  /** A page on which that can be changed. */
  link?: { text: string; to: string };
};

/**
 * Why there's nothing to see, null as long as this device goes over recordings.
 *
 * @param isAllowed Whether devices may check recordings at all
 * @param left How many recordings nobody has checked yet
 * @param hurry Lets this device check them at full speed
 */
function useMessage(
  isAllowed: boolean,
  left: number,
  isHurrying: boolean,
  hurry: () => void,
): Message | null {
  const { t } = useTranslation(["views/system"]);
  const state = useSyncExternalStore(secondLook.subscribe, secondLook.getState);
  const isUnplugged = useSyncExternalStore(
    subscribeDevicePreference,
    isOnBattery,
  );
  const { detection, setIsOn } = useDeviceDetection();
  const start = { text: t("detection.secondLook.start"), run: hurry };

  if (left === 0) {
    return {
      icon: LuCheckCheck,
      text:
        state.status === "off"
          ? t("detection.secondLook.message.done")
          : t("detection.secondLook.message.doneForNow"),
    };
  }

  if (!isAllowed) {
    return {
      icon: LuCirclePause,
      text: t("detection.secondLook.message.disabled"),
      link: { text: t("detection.now.settings"), to: DEVICE_SETTINGS },
    };
  }

  switch (detection.status) {
    case "unavailable":
      return {
        icon: LuCpu,
        text: t("detection.secondLook.message.unavailable"),
      };
    case "off":
      return {
        icon: LuCirclePause,
        text: t("detection.secondLook.message.turnedOff"),
        action: {
          text: t("detection.secondLook.turnOn"),
          run: () => setIsOn(true),
        },
      };
    case "held":
      if (isHurrying) {
        break;
      }

      return {
        icon:
          detection.reason === "battery"
            ? LuBatteryLow
            : LuChartNoAxesColumnIncreasing,
        text:
          detection.reason === "battery"
            ? t("detection.secondLook.message.lowBattery")
            : t("detection.secondLook.message.data"),
        action: { ...start, text: t("detection.secondLook.startAnyway") },
      };
    case "failed":
      return {
        icon: ThisDeviceIcon,
        text: t("detection.secondLook.message.broken"),
        action: {
          text: t("detection.secondLook.retry"),
          run: () => detectionEngine.retry(),
        },
      };
  }

  const retry = {
    text: t("detection.secondLook.retry"),
    run: () => secondLook.retry(),
  };

  switch (state.status) {
    case "loading":
    case "looking":
      return null;
    case "failed":
      return {
        icon: LuServerOff,
        text: t("detection.secondLook.message.failed"),
        action: retry,
      };
    case "off":
      if (isHurrying) {
        return null;
      }

      return isDesktop && isUnplugged
        ? {
            icon: LuBatteryMedium,
            text: t("detection.secondLook.message.battery"),
            action: start,
          }
        : {
            icon: LuCirclePause,
            text: t("detection.secondLook.message.off"),
            action: start,
          };
  }

  switch (state.reason) {
    case "codec":
      return {
        icon: LuVideoOff,
        text: !window.isSecureContext
          ? t("detection.secondLook.message.insecure")
          : "VideoDecoder" in window
            ? t("detection.secondLook.message.codec")
            : t("detection.secondLook.message.outdated"),
      };
    case "gpu":
      return { icon: LuCpu, text: t("detection.secondLook.message.gpu") };
    case "unfit":
      return {
        icon: ThisDeviceIcon,
        text: t("detection.secondLook.message.unfit"),
      };
    case "missing":
      return {
        icon: LuHardDrive,
        text: t("detection.secondLook.message.missing"),
        action: retry,
      };
    default:
      return {
        icon: LuCheckCheck,
        text: t("detection.secondLook.message.wait"),
      };
  }
}

/** Pictures change much faster than anybody could follow. */
const MIN_SHOWN_TIME = 250;
/** Where something was found is worth a closer look. */
const FOUND_SHOWN_TIME = 1000;
const MAX_WIDTH = 960;
/** What a tag above a box takes, as a share of the picture. */
const TAG_ROOM = 0.12;

type ScreenProps = {
  message: Message | null;
  /** Goes with the pictures. */
  children: ReactNode;
};

/** Shows the recordings that this device looks at, with everything it finds. */
function Screen({ message, children }: ScreenProps) {
  const { t } = useTranslation(["views/system", "common"]);
  const { data: config } = useSWR<FrigateConfig>("config", {
    revalidateOnFocus: false,
  });
  const canvasRef = useRef<HTMLCanvasElement>(null);
  const [seen, setSeen] = useState<Omit<SeenPicture, "frame"> | null>(null);
  const [aspect, setAspect] = useState(16 / 9);
  const camera = seen ? config?.cameras[seen.camera] : undefined;
  const filter = useMemo(
    () => (camera ? createObjectFilter(camera) : null),
    [camera],
  );
  // the server also counts less certain ones, if they fit to what comes next
  const objects = (seen?.detections ?? []).filter(
    (detection) =>
      filter?.allows(detection) &&
      detection.score >= filter.limitsOf(detection.label).threshold,
  );
  const hasPicture = !message && seen !== null;
  const hasObjects = useRef(false);
  hasObjects.current = objects.length > 0;

  useEffect(() => {
    let shownAt = 0;

    return secondLook.watch(({ frame, ...picture }) => {
      const now = performance.now();
      const canvas = canvasRef.current;
      const isWorthIt =
        picture.detections.length > 0 || !hasObjects.current
          ? now - shownAt >= MIN_SHOWN_TIME
          : now - shownAt >= FOUND_SHOWN_TIME;

      if (!canvas || !isWorthIt) {
        return;
      }

      const { displayWidth, displayHeight } = frame;
      const scale = Math.min(1, MAX_WIDTH / displayWidth);
      const width = Math.round(displayWidth * scale);
      const height = Math.round(displayHeight * scale);

      if (canvas.width !== width || canvas.height !== height) {
        canvas.width = width;
        canvas.height = height;
        setAspect(width / height);
      }

      canvas.getContext("2d")?.drawImage(frame, 0, 0, width, height);
      shownAt = now;
      setSeen(picture);
    });
  }, []);

  return (
    <figure>
      <div
        className={cn(
          "relative flex aspect-video items-center justify-center overflow-hidden rounded-lg",
          hasPicture ? "bg-black" : "bg-secondary",
        )}
      >
        <div
          className={cn(
            "relative",
            aspect > 16 / 9 ? "w-full" : "h-full",
            !hasPicture && "invisible absolute",
          )}
          style={{ aspectRatio: aspect }}
        >
          <canvas
            ref={canvasRef}
            className="size-full"
            role="img"
            aria-label={t("detection.secondLook.watching")}
          />
          {hasPicture &&
            objects.map(({ label, box: [left, top, right, bottom] }, i) => (
              <div
                key={i}
                className="absolute"
                style={{
                  left: `${left * 100}%`,
                  top: `${top * 100}%`,
                  width: `${(right - left) * 100}%`,
                  height: `${(bottom - top) * 100}%`,
                }}
                data-testid="second-look-object"
              >
                <span className="object-outline" />
                <span
                  className={cn(
                    "absolute left-0 rounded bg-black/70 p-0.5 sm:p-1",
                    top < TAG_ROOM ? "top-0 m-1" : "bottom-full mb-1",
                  )}
                  title={getTranslatedLabel(label)}
                >
                  {getIconForLabel(
                    label,
                    "object",
                    "size-2.5 text-white sm:size-3",
                  )}
                </span>
              </div>
            ))}
        </div>
        {message ? (
          <ScreenMessage message={message} />
        ) : (
          !seen && <ActivityIndicator />
        )}
      </div>
      {!message && (
        <figcaption>
          <p className="mt-2 flex min-h-5 justify-between gap-2 text-sm">
            {seen && (
              <>
                <CameraNameLabel
                  className="truncate smart-capitalize"
                  camera={seen.camera}
                />
                <SeenTime time={seen.time} config={config} />
              </>
            )}
          </p>
          {children}
        </figcaption>
      )}
    </figure>
  );
}

function ScreenMessage({
  message: { icon: Icon, text, action, link },
}: {
  message: Message;
}) {
  return (
    <div className="flex max-w-80 flex-col items-center gap-3 p-4 text-center text-sm text-primary-variant">
      <Icon className="size-7 shrink-0 text-muted-foreground" aria-hidden />
      <p className="text-balance" role="status">
        {text}
      </p>
      {action && (
        <Button size="sm" variant="select" onClick={action.run}>
          {action.text}
        </Button>
      )}
      {link && (
        <Button asChild size="sm" variant="select">
          <Link to={link.to}>{link.text}</Link>
        </Button>
      )}
    </div>
  );
}

function SeenTime({
  time,
  config,
}: {
  time: number;
  config: FrigateConfig | undefined;
}): ReactNode {
  const { t } = useTranslation(["common"]);
  const timeFormat = useTimeFormat(config);
  const text = useFormattedTimestamp(
    time,
    timeFormat === "24hour"
      ? t("time.formattedTimestamp.24hour")
      : t("time.formattedTimestamp.12hour"),
    config?.ui.timezone,
  );

  return (
    <time className="shrink-0 tabular-nums text-muted-foreground">{text}</time>
  );
}

/** How many recordings are checked, and what for. */
function Coverage({ progress }: { progress: SecondLookProgress }) {
  const { t, i18n } = useTranslation(["views/system"]);
  const { data: config } = useSWR<FrigateConfig>("config", {
    revalidateOnFocus: false,
  });
  const cameras = Object.entries(progress.cameras).sort(
    ([a], [b]) =>
      (config?.cameras[a]?.ui.order ?? 0) - (config?.cameras[b]?.ui.order ?? 0),
  );
  const done = cameras.reduce((sum, [, camera]) => sum + camera.done, 0);
  const total = cameras.reduce((sum, [, camera]) => sum + camera.total, 0);
  const format = (count: number) => count.toLocaleString(i18n.language);
  const incomplete = Object.values(config?.cameras ?? {}).filter(
    ({ name, record }) =>
      name in progress.cameras &&
      !record.continuous?.days &&
      !record.motion?.days,
  );

  return (
    <div>
      <p className="flex flex-wrap items-baseline gap-x-1.5">
        <span
          className="text-3xl font-semibold text-primary"
          data-testid="second-look-done"
        >
          {format(done)}
        </span>
        <span className="text-sm text-muted-foreground">
          {t("detection.secondLook.checked", {
            count: total,
            total: format(total),
          })}
        </span>
      </p>
      <Bar className="mt-3 h-2" share={done / (total || 1)} />
      <p className="mt-2 text-sm text-muted-foreground">
        {progress.total_found > 0
          ? t("detection.secondLook.found", {
              count: progress.total_found,
              number: format(progress.total_found),
            })
          : t("detection.secondLook.foundNothing")}
      </p>
      <ul
        className={cn(
          "mt-4 grid gap-x-6 gap-y-2.5 text-sm",
          cameras.length > 8 && "sm:grid-cols-2",
        )}
      >
        {cameras.map(([name, camera]) => (
          <li
            key={name}
            className="grid grid-cols-[minmax(0,1fr)_auto] items-center gap-x-3 gap-y-1"
          >
            <CameraNameLabel
              className="truncate smart-capitalize"
              camera={name}
            />
            <span className="text-xs tabular-nums text-muted-foreground">
              {t("detection.secondLook.checkedOnCamera", {
                done: format(camera.done),
                total: format(camera.total),
              })}
            </span>
            <Bar
              className="col-span-2 h-1"
              share={camera.done / (camera.total || 1)}
            />
          </li>
        ))}
      </ul>
      {incomplete.length > 0 && (
        <p className="mt-4 text-sm text-muted-foreground">
          <Trans
            ns="views/system"
            i18nKey="detection.secondLook.incomplete"
            count={incomplete.length}
            components={{ cameras: <CameraNames cameras={incomplete} /> }}
          />{" "}
          <Link className="text-selected underline" to={RECORDING_SETTINGS}>
            {t("detection.secondLook.recordingSettings")}
          </Link>
        </p>
      )}
    </div>
  );
}

/** Lists cameras in a sentence. */
function CameraNames({ cameras }: { cameras: CameraConfig[] }) {
  const { i18n } = useTranslation();

  return new Intl.ListFormat(i18n.language)
    .formatToParts(
      cameras.map((camera) => resolveCameraName(undefined, camera)),
    )
    .map(({ type, value }, index) =>
      type === "element" ? (
        <span key={index} className="smart-capitalize">
          {value}
        </span>
      ) : (
        value
      ),
    );
}

/** The numbers next to it tell the same. */
function Bar({ className, share }: { className: string; share: number }) {
  return (
    <div
      className={cn("overflow-hidden rounded-full bg-secondary", className)}
      aria-hidden
    >
      <div
        className="h-full rounded-full bg-selected transition-[width] duration-200"
        style={{ width: `${share * 100}%` }}
      />
    </div>
  );
}
