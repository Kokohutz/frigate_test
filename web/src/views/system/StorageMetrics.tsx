import { CombinedStorageGraph } from "@/components/graph/CombinedStorageGraph";
import { StorageGraph } from "@/components/graph/StorageGraph";
import { CameraStorage, FrigateStats } from "@/types/stats";
import { useEffect, useMemo } from "react";
import {
  Popover,
  PopoverContent,
  PopoverTrigger,
} from "@/components/ui/popover";
import useSWR from "swr";
import { CiCircleAlert } from "react-icons/ci";
import { FrigateConfig } from "@/types/frigateConfig";
import {
  useFormattedTimestamp,
  useTimeFormat,
  useTimezone,
} from "@/hooks/use-date-utils";
import { RecordingsSummary } from "@/types/review";
import { useTranslation } from "react-i18next";
import { TZDate } from "react-day-picker";
import { Link } from "react-router-dom";
import { useDocDomain } from "@/hooks/use-doc-domain";
import { LuExternalLink, LuHardDrive, LuSettings } from "react-icons/lu";
import { FaExclamationTriangle } from "react-icons/fa";
import ActivityIndicator from "@/components/indicators/activity-indicator";
import RecordingPlace from "@/components/storage/RecordingPlace";
import StorageLimits from "@/components/storage/StorageLimits";
import TwoDisks from "@/components/second-disk/TwoDisks";
import { useSecondDisk } from "@/hooks/use-second-disk";
import { MIB_PER_GB } from "@/lib/storageLimit";
import { cn } from "@/lib/utils";
import { getShortUnitSize } from "@/utils/storageUtil";

type StorageMetricsProps = {
  setLastUpdated: (last: number) => void;
  isActive: boolean;
};
export default function StorageMetrics({
  setLastUpdated,
  isActive,
}: StorageMetricsProps) {
  const { data: cameraStorage } = useSWR<CameraStorage>("recordings/storage");
  const { data: stats } = useSWR<FrigateStats>("stats");
  const { data: config } = useSWR<FrigateConfig>("config", {
    revalidateOnFocus: false,
  });
  const { t, i18n } = useTranslation(["views/system"]);
  const timezone = useTimezone(config);
  const { getLocaleDocUrl } = useDocDomain();
  const { disks, error: disksError } = useSecondDisk(isActive);
  const hasSecondDisk = !!disks?.path;
  const secondSpace = disks?.second?.space;

  const totalStorage = useMemo(() => {
    if (!cameraStorage || !stats) {
      return undefined;
    }

    const first = stats.service.storage["/media/frigate/recordings"];
    let camera = 0;
    Object.values(cameraStorage).forEach((cam) => (camera += cam.usage));

    return {
      // some of the recordings may be on a disk that isn't connected
      used: Math.max(first["used"] + (secondSpace?.used ?? 0), camera),
      camera,
      total: first["total"] + (secondSpace?.total ?? 0),
    };
  }, [cameraStorage, stats, secondSpace]);

  useEffect(() => {
    if (totalStorage) {
      setLastUpdated(Math.floor(Date.now() / 1000));
    }
  }, [totalStorage, setLastUpdated]);

  // recordings summary

  const { data: recordingsSummary } = useSWR<RecordingsSummary>([
    "recordings/summary",
    {
      timezone: timezone,
    },
  ]);

  const earliestDate = useMemo(() => {
    const keys = Object.keys(recordingsSummary || {});
    return keys.length
      ? new TZDate(keys[0] + "T00:00:00", timezone).getTime() / 1000
      : null;
  }, [recordingsSummary, timezone]);

  const timeFormat = useTimeFormat(config);
  const format = useMemo(() => {
    return t(`time.formattedTimestampMonthDayYear.${timeFormat}`, {
      ns: "common",
    });
  }, [t, timeFormat]);

  const formattedEarliestDate = useFormattedTimestamp(
    earliestDate || 0,
    format,
    timezone,
  );

  const shmFrameLifetime = useMemo(() => {
    if (!stats || !config) {
      return undefined;
    }

    const shmFrameCount = stats.service.storage["/dev/shm"]?.shm_frame_count;

    if (!shmFrameCount || shmFrameCount <= 0) {
      return undefined;
    }

    let maxCameraFps = 0;

    for (const [name, camStats] of Object.entries(stats.cameras)) {
      if (config.cameras[name]?.enabled && camStats.camera_fps > 0) {
        maxCameraFps = Math.max(maxCameraFps, camStats.camera_fps);
      }
    }

    if (maxCameraFps === 0) {
      return undefined;
    }

    return {
      frames: shmFrameCount,
      lifetime: Math.round((shmFrameCount / maxCameraFps) * 10) / 10,
    };
  }, [stats, config]);

  if (
    !cameraStorage ||
    !stats ||
    !totalStorage ||
    !config ||
    (!disks && !disksError)
  ) {
    return (
      <div className="flex size-full items-center justify-center">
        <ActivityIndicator />
      </div>
    );
  }

  const limit = (config.record.max_gb ?? 0) * MIB_PER_GB;
  const others = limit ? (stats.service.other_files_size ?? 0) : 0;

  return (
    <div className="scrollbar-container mt-4 flex size-full flex-col overflow-y-auto">
      <div className="text-sm font-medium text-muted-foreground">
        {t("storage.overview")}
      </div>
      <StorageLimits config={config} stats={stats} cameras={cameraStorage} />
      <RecordingPlace />
      <div
        className={cn(
          "mt-2 grid grid-cols-1 gap-2",
          hasSecondDisk ? "sm:grid-cols-2" : "sm:grid-cols-3",
        )}
      >
        {hasSecondDisk ? (
          <div className="rounded-lg bg-background_alt p-2.5 sm:col-span-2 md:rounded-2xl">
            <div className="mb-5 flex items-center justify-between gap-2">
              {t("storage.recordings.title")}
              <Link
                to="/settings?page=globalSecondDisk"
                className="flex items-center gap-1.5 rounded-sm text-sm text-primary-variant hover:text-primary focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
              >
                <LuSettings aria-hidden className="size-4" />
                {t("storage.secondDisk.settings")}
              </Link>
            </div>
            <TwoDisks isActive={isActive} />
          </div>
        ) : (
          <div className="flex-col rounded-lg bg-background_alt p-2.5 md:rounded-2xl">
            <div className="mb-5 flex flex-row items-center justify-between">
              {t("storage.recordings.title")}
              <Popover>
                <PopoverTrigger asChild>
                  <button
                    className="focus:outline-none"
                    aria-label={t(
                      "storage.cameraStorage.unusedStorageInformation",
                    )}
                  >
                    <CiCircleAlert
                      className="size-5"
                      aria-label={t(
                        "storage.cameraStorage.unusedStorageInformation",
                      )}
                    />
                  </button>
                </PopoverTrigger>
                <PopoverContent className="w-80">
                  <div className="space-y-2">
                    {t("storage.recordings.tips")}
                  </div>
                </PopoverContent>
              </Popover>
            </div>
            <StorageGraph
              graphId="general-recordings"
              used={totalStorage.camera + others}
              total={
                limit ? Math.min(limit, totalStorage.total) : totalStorage.total
              }
            />
            {others > 0 && (
              <div className="mt-2 text-xs text-primary-variant">
                {t("storage.limits.others", {
                  size: getShortUnitSize(others, i18n.language),
                })}
              </div>
            )}
            {earliestDate && (
              <div className="mt-2 text-xs text-primary-variant">
                <span className="font-medium">
                  {t("storage.recordings.earliestRecording")}
                </span>{" "}
                {formattedEarliestDate}
              </div>
            )}
            {disks && (
              <Link
                to="/settings?page=globalSecondDisk"
                className="mt-2 inline-flex items-center gap-1.5 rounded-sm text-xs text-primary-variant underline-offset-4 hover:underline focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
              >
                <LuHardDrive aria-hidden className="size-3.5" />
                {t("storage.secondDisk.add")}
              </Link>
            )}
          </div>
        )}
        <div className="flex-col rounded-lg bg-background_alt p-2.5 md:rounded-2xl">
          <div className="mb-5">/tmp/cache</div>
          <StorageGraph
            graphId="general-cache"
            used={stats.service.storage["/tmp/cache"]["used"]}
            total={stats.service.storage["/tmp/cache"]["total"]}
          />
        </div>
        <div className="flex-col rounded-lg bg-background_alt p-2.5 md:rounded-2xl">
          <div className="mb-5 flex flex-row items-center justify-between">
            /dev/shm
            <div className="flex flex-row items-center gap-2">
              {shmFrameLifetime && (
                <Popover>
                  <PopoverTrigger asChild>
                    <button
                      className="focus:outline-none"
                      aria-label={t("storage.shm.frameLifetime.title")}
                    >
                      <CiCircleAlert
                        className="size-5"
                        aria-label={t("storage.shm.frameLifetime.title")}
                      />
                    </button>
                  </PopoverTrigger>
                  <PopoverContent className="w-80">
                    <div className="space-y-2">
                      {t("storage.shm.frameLifetime.description", {
                        frames: shmFrameLifetime.frames,
                        lifetime: shmFrameLifetime.lifetime,
                      })}
                    </div>
                  </PopoverContent>
                </Popover>
              )}
              {stats.service.storage["/dev/shm"]["total"] <
                (stats.service.storage["/dev/shm"]["min_shm"] ?? 0) && (
                <Popover>
                  <PopoverTrigger asChild>
                    <button
                      className="focus:outline-none"
                      aria-label={t("storage.shm.title")}
                    >
                      <FaExclamationTriangle
                        className="size-5 text-danger"
                        aria-label={t("storage.shm.title")}
                      />
                    </button>
                  </PopoverTrigger>
                  <PopoverContent className="w-80">
                    <div className="space-y-2">
                      {t("storage.shm.warning", {
                        total: stats.service.storage["/dev/shm"]["total"],
                        min_shm: stats.service.storage["/dev/shm"]["min_shm"],
                      })}
                      <div className="mt-2 flex items-center text-primary">
                        <Link
                          to={getLocaleDocUrl(
                            "frigate/installation#calculating-required-shm-size",
                          )}
                          target="_blank"
                          rel="noopener noreferrer"
                          className="inline"
                        >
                          {t("readTheDocumentation", { ns: "common" })}
                          <LuExternalLink className="ml-2 inline-flex size-3" />
                        </Link>
                      </div>
                    </div>
                  </PopoverContent>
                </Popover>
              )}
            </div>
          </div>
          <StorageGraph
            graphId="general-shared-memory"
            used={stats.service.storage["/dev/shm"]["used"]}
            total={stats.service.storage["/dev/shm"]["total"]}
          />
        </div>
      </div>
      <div className="mt-4 text-sm font-medium text-muted-foreground">
        {t("storage.cameraStorage.title")}
      </div>
      <div className="mt-4 bg-background_alt p-2.5 md:rounded-2xl">
        <CombinedStorageGraph
          graphId={`single-storage`}
          cameraStorage={cameraStorage}
          totalStorage={totalStorage}
        />
      </div>
    </div>
  );
}
