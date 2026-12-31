import { ReactNode } from "react";
import { useTranslation } from "react-i18next";
import { Link } from "react-router-dom";
import useSWR from "swr";
import ActivityIndicator from "@/components/indicators/activity-indicator";
import SwitchWithDescription from "@/components/input/SwitchWithDescription";
import { Button } from "@/components/ui/button";
import {
  Popover,
  PopoverContent,
  PopoverTrigger,
} from "@/components/ui/popover";
import {
  DeviceDetection,
  useDeviceDetection,
} from "@/hooks/use-device-detection";
import { ThisDeviceIcon, useDeviceName } from "@/hooks/use-device-name";
import { useGpuReason } from "@/hooks/use-gpu-reason";
import { useServerHelp } from "@/hooks/use-server-help";
import { detectionEngine } from "@/lib/browser-detection/engine";
import { showGpuHelp } from "@/lib/gpu/help";
import { GpuTrouble } from "@/lib/gpu/trouble";
import { cn } from "@/lib/utils";
import type { DetectionWorkers } from "@/types/stats";

type DeviceDetectionChipProps = {
  className?: string;
  /**
   * statusbar: a line of text between others
   * overlay: stands on its own on top of a picture
   * button: an icon in a row of buttons
   */
  variant: "statusbar" | "overlay" | "button";
};

function formatTime(milliseconds: number): string {
  return milliseconds.toFixed(milliseconds < 10 ? 1 : 0);
}

/** Tells what this device does for the live picture, and opens the details. */
export default function DeviceDetectionChip({
  className,
  variant,
}: DeviceDetectionChipProps) {
  const { t } = useTranslation(["views/live"]);
  const { detection } = useDeviceDetection();
  const getDeviceName = useDeviceName();

  if (detection.status === "unavailable") {
    return null;
  }

  let text: ReactNode;

  switch (detection.status) {
    case "running":
      text = (
        <>
          {detection.device.kind === "gpu"
            ? getDeviceName(detection.device)
            : t("deviceDetection.short.cpu")}
          {detection.lookTime !== null && (
            <span className="tabular-nums opacity-70">
              {t("deviceDetection.details.milliseconds", {
                time: formatTime(detection.lookTime),
              })}
            </span>
          )}
        </>
      );
      break;
    case "loading":
      text = t("deviceDetection.short.loading");
      break;
    case "failed":
      text = t("deviceDetection.short.failed");
      break;
    case "idle":
      text = t("deviceDetection.short.idle");
      break;
    default:
      text = t("deviceDetection.short.off");
  }

  const isLooking = detection.status === "running" && detection.rate > 0;
  const icon =
    detection.status === "loading" ? (
      <ActivityIndicator
        className="shrink-0"
        size={variant === "button" ? 20 : 16}
      />
    ) : (
      <ThisDeviceIcon
        className={cn(
          "shrink-0",
          variant === "button" ? "size-5" : "size-4",
          isLooking && variant !== "button" && "text-selected",
          detection.status === "failed" && "text-danger",
        )}
      />
    );

  return (
    <Popover>
      <PopoverTrigger asChild>
        {variant === "button" ? (
          <Button
            className={cn(
              isLooking && "bg-selected text-white hover:bg-selected/90",
              className,
            )}
            size="sm"
            aria-label={t("deviceDetection.title")}
            data-testid="device-detection-chip"
          >
            {icon}
          </Button>
        ) : (
          <button
            type="button"
            className={cn(
              "flex items-center gap-2 text-sm",
              variant === "statusbar"
                ? "hover:underline"
                : "h-8 rounded-full bg-background_alt/90 px-3 text-primary-variant shadow-sm transition-colors hover:bg-background_alt",
              className,
            )}
            data-testid="device-detection-chip"
          >
            {icon}
            {text}
          </button>
        )}
      </PopoverTrigger>
      <PopoverContent
        side={variant === "button" ? "bottom" : "top"}
        align={variant === "button" ? "end" : "start"}
        sideOffset={8}
        collisionPadding={8}
        className="w-80 max-w-[calc(100vw-1rem)]"
      >
        <DeviceDetectionDetails />
      </PopoverContent>
    </Popover>
  );
}

/** The switches for this device, and how it's doing. */
export function DeviceDetectionDetails() {
  const { t } = useTranslation(["views/live"]);
  const { detection, isOn, setIsOn } = useDeviceDetection();
  const help = useServerHelp();

  return (
    <div className="flex flex-col gap-4 text-sm">
      <SwitchWithDescription
        id="device-detection"
        label={t("deviceDetection.title")}
        description={t("deviceDetection.description")}
        checked={isOn}
        onCheckedChange={setIsOn}
      />
      {help.isWanted && isOn && (
        <SwitchWithDescription
          id="device-detection-help"
          label={t("deviceDetection.help.title")}
          description={t("deviceDetection.help.description")}
          checked={help.isOn}
          onCheckedChange={help.setIsOn}
        />
      )}
      <DetectionStatus detection={detection} />
    </div>
  );
}

const LEVELS = ["light", "medium", "strong", "strongest"] as const;
const toLevel = (level: number) => LEVELS[Math.min(level, LEVELS.length - 1)];

function DetectionStatus({ detection }: { detection: DeviceDetection }) {
  const { t, i18n } = useTranslation(["views/live"]);
  const getDeviceName = useDeviceName();
  const help = useServerHelp();

  switch (detection.status) {
    case "running": {
      const { device, level, rate, lookTime, maxRate, gpuTrouble } = detection;

      return (
        <div className="flex flex-col gap-3 border-t border-secondary-highlight pt-3">
          <dl className="grid grid-cols-[auto_1fr] gap-x-4 gap-y-1 *:tabular-nums [&>dt]:text-muted-foreground">
            <dt>{t("deviceDetection.details.device")}</dt>
            <dd>{getDeviceName(device)}</dd>
            {level !== null && (
              <>
                <dt>{t("deviceDetection.details.model")}</dt>
                <dd>{t(`deviceDetection.details.levels.${toLevel(level)}`)}</dd>
              </>
            )}
            {device.size && (
              <>
                <dt>{t("deviceDetection.details.size")}</dt>
                <dd>
                  {t("deviceDetection.details.pixels", { ...device.size })}
                </dd>
              </>
            )}
            {device.kind === "gpu" && (
              <>
                <dt>{t("deviceDetection.details.precision")}</dt>
                <dd>
                  {device.half
                    ? t("deviceDetection.details.half")
                    : t("deviceDetection.details.full")}
                </dd>
              </>
            )}
            {typeof device.deviation === "number" && (
              <>
                <dt>{t("deviceDetection.details.test")}</dt>
                <dd>
                  {t("deviceDetection.details.passed", {
                    percent: (device.deviation * 100).toLocaleString(
                      i18n.language,
                      { maximumSignificantDigits: 2 },
                    ),
                  })}
                </dd>
              </>
            )}
            {lookTime !== null && (
              <>
                <dt>{t("deviceDetection.details.time")}</dt>
                <dd>
                  {t("deviceDetection.details.milliseconds", {
                    time: formatTime(lookTime),
                  })}
                </dd>
              </>
            )}
            {maxRate !== null && (
              <>
                <dt>{t("deviceDetection.details.possible")}</dt>
                <dd>{t("deviceDetection.details.rate", { count: maxRate })}</dd>
              </>
            )}
            <dt>{t("deviceDetection.details.speed")}</dt>
            <dd>
              {rate > 0
                ? t("deviceDetection.details.rate", { count: rate })
                : t("deviceDetection.details.waiting")}
            </dd>
            {help.isConnected && (
              <>
                <dt>{t("deviceDetection.details.server")}</dt>
                <dd>
                  {t("deviceDetection.details.answers", {
                    count: help.answers,
                    number: help.answers.toLocaleString(i18n.language),
                  })}
                </dd>
                <ServerRest />
              </>
            )}
          </dl>
          {rate > 0 && maxRate !== null && rate < maxRate && (
            <p className="text-pretty text-xs text-muted-foreground">
              {t("deviceDetection.details.sparing")}
            </p>
          )}
          {gpuTrouble && <GpuTroubleNote trouble={gpuTrouble} />}
        </div>
      );
    }
    case "loading":
      return (
        <StatusText icon={<ActivityIndicator className="shrink-0" size={16} />}>
          {t("deviceDetection.loading")}
        </StatusText>
      );
    case "idle":
      return <StatusText>{t("deviceDetection.idle")}</StatusText>;
    case "held":
      return (
        <StatusText>{t(`deviceDetection.held.${detection.reason}`)}</StatusText>
      );
    case "failed":
      return (
        <div className="flex flex-col items-start gap-2 border-t border-secondary-highlight pt-3">
          <p>{t("deviceDetection.failed")}</p>
          <p className="max-h-20 w-full overflow-y-auto text-xs text-muted-foreground [overflow-wrap:anywhere]">
            {detection.message}
          </p>
          <Button
            variant="select"
            size="sm"
            onClick={() => detectionEngine.retry()}
          >
            {t("deviceDetection.retry")}
          </Button>
        </div>
      );
    default:
      return null;
  }
}

/** At how many cameras the server can rest, because nothing moves or a device watches. */
function ServerRest() {
  const { t } = useTranslation(["views/live"]);
  const { data } = useSWR<DetectionWorkers>("browser_detection/devices", {
    refreshInterval: 3000,
  });
  const cameras = Object.values(data?.cameras ?? {}).filter(
    ({ state }) => state !== "off",
  );
  const resting = cameras.filter(({ state }) => state !== "awake").length;

  if (cameras.length === 0) {
    return null;
  }

  return (
    <>
      <dt>{t("deviceDetection.details.rest")}</dt>
      <dd>
        <Link className="text-selected underline" to="/system#detection">
          {resting === 0
            ? t("deviceDetection.details.restsNowhere")
            : resting < cameras.length
              ? t("deviceDetection.details.restsSomewhere", {
                  resting,
                  count: cameras.length,
                })
              : t("deviceDetection.details.restsEverywhere", {
                  count: cameras.length,
                })}
        </Link>
      </dd>
    </>
  );
}

/** Why the CPU has to do it. */
function GpuTroubleNote({ trouble }: { trouble: GpuTrouble }) {
  const { t } = useTranslation(["views/live"]);
  const getReason = useGpuReason();

  return (
    <div className="flex flex-col gap-3 border-t border-secondary-highlight pt-3">
      <div className="flex flex-col gap-1">
        <p className="font-medium">{t("gpuHelp.why")}</p>
        <p className="text-pretty [overflow-wrap:anywhere]">
          {getReason(trouble)}
        </p>
      </div>
      <div className="flex flex-wrap gap-2">
        <Button variant="select" size="sm" onClick={() => showGpuHelp(trouble)}>
          {t("gpuHelp.open")}
        </Button>
        <Button size="sm" onClick={() => detectionEngine.retry()}>
          {t("deviceDetection.retry")}
        </Button>
      </div>
    </div>
  );
}

type StatusTextProps = { icon?: ReactNode; children: ReactNode };

function StatusText({ icon, children }: StatusTextProps) {
  return (
    <p
      className="flex items-center gap-2 border-t border-secondary-highlight pt-3"
      aria-live="polite"
    >
      {icon}
      {children}
    </p>
  );
}
