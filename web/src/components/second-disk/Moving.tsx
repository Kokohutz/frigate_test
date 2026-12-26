import { useState } from "react";
import { useTranslation } from "react-i18next";
import { FaTriangleExclamation } from "react-icons/fa6";
import { LuCheck } from "react-icons/lu";
import { toast } from "sonner";
import ActivityIndicator from "@/components/indicators/activity-indicator";
import { Button } from "@/components/ui/button";
import { Progress } from "@/components/ui/progress";
import { useSecondDisk } from "@/hooks/use-second-disk";
import { useTimeText } from "@/hooks/use-time-text";
import { cn } from "@/lib/utils";
import { SecondDiskStatus } from "@/types/secondDisk";
import { getErrorMessage } from "@/utils/errorUtil";
import { getShortUnitSize } from "@/utils/storageUtil";

type MovingProps = {
  disks: SecondDiskStatus;
  act: ReturnType<typeof useSecondDisk>["act"];
};

/** What moves right now, and when that happens the next time. */
export default function Moving({ disks, act }: MovingProps) {
  const { t, i18n } = useTranslation(["views/settings"]);
  const timeText = useTimeText();
  const format = (size: number) => getShortUnitSize(size, i18n.language);
  const { run, due, last, next, second } = disks;

  if (run) {
    const size = Math.max(run.size, run.moved_size);

    return (
      <div className="flex flex-col gap-2">
        <p className="text-sm">
          {t("secondDisk.moving", {
            moved: format(run.moved_size),
            size: format(size),
          })}
          {run.is_early && (
            <span className="text-muted-foreground">
              {" "}
              {t("secondDisk.early")}
            </span>
          )}
        </p>
        <Progress
          aria-label={t("secondDisk.progress")}
          className="h-1.5"
          value={size > 0 ? (run.moved_size / size) * 100 : 0}
        />
        <FullDisk disks={disks} />
      </div>
    );
  }

  if (!disks.enabled) {
    return (
      <p className="max-w-prose text-pretty text-sm text-muted-foreground">
        {second?.count ? t("secondDisk.off.used") : t("secondDisk.off.unused")}
      </p>
    );
  }

  // what's wrong is told in the place of the second disk
  if (disks.problem) {
    return null;
  }

  return (
    <div className="flex min-h-9 flex-wrap items-center justify-between gap-x-4 gap-y-2 text-sm">
      <div className="min-w-0 max-w-prose">
        {disks.is_full ? (
          <FullDisk disks={disks} />
        ) : due.count > 0 ? (
          <p className="text-pretty">
            {next
              ? t("secondDisk.due.at", {
                  size: format(due.size),
                  time: timeText(next, "minute"),
                })
              : t("secondDisk.due.soon", { size: format(due.size) })}
          </p>
        ) : (
          <p className="flex items-center gap-2">
            <LuCheck aria-hidden className="size-4 shrink-0 text-success" />
            {second?.count
              ? t("secondDisk.due.nothing")
              : t("secondDisk.due.notYet")}
          </p>
        )}
        {last && (
          <p
            className={cn(
              "text-xs text-muted-foreground",
              // below the text, not below its icon
              disks.is_full ? "ml-6 mt-1.5" : "mt-0.5",
            )}
          >
            {t("secondDisk.last", {
              size: format(last.moved_size),
              day: timeText(last.time, "day"),
              time: timeText(last.time, "minute"),
            })}
          </p>
        )}
      </div>
      {due.count > 0 && !disks.is_full && <MoveNow act={act} />}
    </div>
  );
}

function MoveNow({ act }: Pick<MovingProps, "act">) {
  const { t } = useTranslation(["views/settings"]);
  const [isWaiting, setIsWaiting] = useState(false);

  const move = async () => {
    setIsWaiting(true);

    try {
      await act("move");
    } catch (error) {
      toast.error(
        t("secondDisk.actionFailed", { error: getErrorMessage(error) }),
        { position: "top-center" },
      );
    } finally {
      setIsWaiting(false);
    }
  };

  return (
    <Button size="sm" variant="outline" disabled={isWaiting} onClick={move}>
      {isWaiting && <ActivityIndicator className="mr-2 size-4" size={16} />}
      {t("secondDisk.moveNow")}
    </Button>
  );
}

function FullDisk({ disks }: Pick<MovingProps, "disks">) {
  const { t } = useTranslation(["views/settings"]);

  return (
    (disks.is_full || disks.are_both_full) && (
      <p className="flex max-w-prose items-start gap-2 text-sm">
        <FaTriangleExclamation
          aria-hidden
          className="mt-0.5 size-4 shrink-0 text-yellow-500"
        />
        <span className="text-pretty">
          {disks.are_both_full
            ? t("secondDisk.bothFull")
            : t("secondDisk.full")}
        </span>
      </p>
    )
  );
}
