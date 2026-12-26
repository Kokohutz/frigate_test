import { useTranslation } from "react-i18next";
import { LuArchive, LuHardDrive } from "react-icons/lu";
import { DiskBar } from "@/components/second-disk/Disk";
import { Skeleton } from "@/components/ui/skeleton";
import type { CameraNow } from "@/hooks/use-cameras-now";
import { useDiskProblemText } from "@/hooks/use-disk-problem-text";
import { useTimeText } from "@/hooks/use-time-text";
import type { CameraConfig } from "@/types/frigateConfig";
import type {
  DiskContents,
  DiskSpace,
  SecondDiskStatus,
} from "@/types/secondDisk";
import type { CameraStorage, FrigateStats } from "@/types/stats";
import { getShortUnitSize } from "@/utils/storageUtil";
import Station, { Detail, Fact, LeftOut, TextLink, Trouble } from "./Station";

const SETTINGS = "/settings?page=globalRecording";
const STORAGE = "/system#storage";
const SECOND_DISK = "/settings?page=globalSecondDisk";

type RecordingsStationProps = {
  cameras: CameraConfig[];
  now: Record<string, CameraNow>;
  storage?: CameraStorage;
  disks?: SecondDiskStatus;
  hasFailed: boolean;
  stats?: FrigateStats;
};

/** What's kept of the video, and for how long there's room. */
export default function RecordingsStation({
  cameras,
  now,
  storage,
  disks,
  hasFailed,
  stats,
}: RecordingsStationProps) {
  const { t, i18n } = useTranslation(["views/pipeline", "views/system"]);
  const missing = cameras.filter(
    ({ name }) => now[name]?.isOn && !now[name].isRecorded,
  );
  const isOff =
    missing.length > 0 && !cameras.some(({ name }) => now[name]?.isRecorded);
  const rate = Object.values(storage ?? {}).reduce(
    (sum, { bandwidth }) => sum + bandwidth,
    0,
  );

  return (
    <Station
      area="recordings"
      icon={LuArchive}
      title={t("recordings.title")}
      to={STORAGE}
      settings={{ to: SETTINGS, text: t("recordings.settings") }}
    >
      {isOff ? (
        <p className="text-pretty text-muted-foreground">
          {t("recordings.off")}{" "}
          <TextLink to={SETTINGS} text={t("recordings.turnOn")} />
        </p>
      ) : (
        rate > 0 && (
          <Fact
            value={getShortUnitSize(rate, i18n.language)}
            unit={t("recordings.perHour")}
          />
        )
      )}
      {disks ? (
        <Disks disks={disks} />
      ) : hasFailed ? (
        <Trouble>{t("failed")}</Trouble>
      ) : (
        <Skeleton className="h-20 w-full rounded-lg" />
      )}
      {!isOff && <LeftOut name={t("recordings.missing")} cameras={missing} />}
      {disks?.are_both_full ? (
        <Trouble>{t("recordings.full")}</Trouble>
      ) : (
        stats?.service.retention_unmet && (
          <Trouble>
            {t("stats.retentionUnmet", { ns: "views/system" })}.
          </Trouble>
        )
      )}
    </Station>
  );
}

function Disks({ disks }: { disks: SecondDiskStatus }) {
  const { t } = useTranslation(["views/pipeline", "views/settings"]);
  const timeText = useTimeText();
  const problemText = useDiskProblemText();
  const { first, second, problem, run } = disks;
  const hasSecond = disks.path !== "" && (disks.enabled || !!second?.count);
  const oldest = Math.min(first.oldest ?? Infinity, second?.oldest ?? Infinity);

  return (
    <>
      <div className="flex flex-col gap-3">
        <Disk
          name={
            hasSecond ? t("secondDisk.first", { ns: "views/settings" }) : null
          }
          space={first.space}
          recordings={first}
        />
        {hasSecond && second?.space && (
          <Disk
            name={t("secondDisk.second", { ns: "views/settings" })}
            space={second.space}
            recordings={second}
          />
        )}
      </div>
      {oldest === Infinity ? (
        <p className="text-muted-foreground">{t("recordings.nothing")}</p>
      ) : (
        <Detail name={t("recordings.oldest")} value={timeText(oldest, "day")} />
      )}
      {run && (
        <p className="text-pretty text-muted-foreground">
          {t("recordings.moving")}
        </p>
      )}
      {hasSecond && disks.is_checked && problem && (
        <Trouble action={{ to: SECOND_DISK, text: t("recordings.check") }}>
          {problemText(problem).title}.
        </Trouble>
      )}
    </>
  );
}

type DiskProps = {
  /** Null if there's only one. */
  name: string | null;
  space: DiskSpace;
  recordings: DiskContents;
};

function Disk({ name, space, recordings }: DiskProps) {
  const { t, i18n } = useTranslation(["views/pipeline"]);
  const format = (size: number) => getShortUnitSize(size, i18n.language);

  return (
    <div className="flex flex-col gap-1.5">
      <DiskBar space={space} recordings={recordings} />
      <p className="flex flex-wrap justify-between gap-x-3 text-xs tabular-nums text-muted-foreground">
        <span className="flex items-center gap-1.5">
          <LuHardDrive aria-hidden className="size-3.5 shrink-0" />
          {name
            ? t("recordings.on", { disk: name, size: format(recordings.size) })
            : format(recordings.size)}
        </span>
        <span>{t("recordings.free", { size: format(space.free) })}</span>
      </p>
    </div>
  );
}
