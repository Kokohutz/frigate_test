import { ReactNode } from "react";
import { useTranslation } from "react-i18next";
import { LuArrowDown, LuArrowRight } from "react-icons/lu";
import useSWR from "swr";
import { Disk, DiskUsage } from "@/components/second-disk/Disk";
import DiskTrouble from "@/components/second-disk/DiskTrouble";
import Moving from "@/components/second-disk/Moving";
import ActivityIndicator from "@/components/indicators/activity-indicator";
import { Skeleton } from "@/components/ui/skeleton";
import { useSecondDisk } from "@/hooks/use-second-disk";
import { cn } from "@/lib/utils";
import { FrigateConfig } from "@/types/frigateConfig";

type TwoDisksProps = {
  /** Whether somebody can see it. */
  isActive?: boolean;
  /** What to show in the place of the second disk as long as there is none. */
  children?: ReactNode;
};

/** What's on the first and on the second disk, and what moves between them. */
export default function TwoDisks({ isActive, children }: TwoDisksProps) {
  const { t } = useTranslation(["views/settings"]);
  const { data: config } = useSWR<FrigateConfig>("config", {
    revalidateOnFocus: false,
  });
  const { disks, error, act } = useSecondDisk(isActive);

  if (!disks) {
    return error ? (
      <p className="text-sm text-muted-foreground">{t("secondDisk.failed")}</p>
    ) : (
      <Skeleton className="h-52 w-full rounded-lg" />
    );
  }

  const { first, second, problem } = disks;
  const isChosen = disks.path !== "";

  return (
    <div className="flex flex-col gap-5">
      <div className="flex flex-col gap-3 lg:flex-row lg:gap-5">
        <Disk name={t("secondDisk.first")} path="/media/frigate">
          <DiskUsage space={first.space} recordings={first} />
        </Disk>
        <Way
          days={config?.second_disk?.after_days ?? 0}
          isOpen={disks.enabled && isChosen && !problem}
          isMoving={!!disks.run}
          isOff={isChosen && !disks.enabled}
        />
        <Disk name={t("secondDisk.second")} path={disks.path}>
          {!isChosen && children}
          {second?.space ? (
            <DiskUsage space={second.space} recordings={second} />
          ) : (
            isChosen &&
            !disks.is_checked && (
              <p className="flex items-center gap-2 text-muted-foreground">
                <ActivityIndicator className="size-4" size={16} />
                {t("secondDisk.checking")}
              </p>
            )
          )}
          {problem && (isChosen || !children) && (
            <DiskTrouble disks={disks} problem={problem} act={act} />
          )}
        </Disk>
      </div>
      {isChosen && <Moving disks={disks} act={act} />}
    </div>
  );
}

type WayProps = {
  days: number;
  /** Whether something can move at all. */
  isOpen: boolean;
  isMoving: boolean;
  /** Whether somebody has switched it off. */
  isOff: boolean;
};

/** The way that recordings take when they get older. */
function Way({ days, isOpen, isMoving, isOff }: WayProps) {
  const { t } = useTranslation(["views/settings"]);

  return (
    <div className="flex items-center gap-3 text-xs text-muted-foreground lg:w-24 lg:shrink-0 lg:flex-col lg:items-stretch lg:justify-start lg:gap-2 lg:pt-3 lg:text-center">
      <div className="flex flex-col items-center lg:flex-row">
        <div className="relative h-9 w-1.5 [container-type:size] lg:h-1.5 lg:w-auto lg:flex-1">
          <span
            className={cn(
              "absolute inset-y-0 left-1/2 -translate-x-1/2 border-l border-muted-foreground/50 lg:inset-x-0 lg:inset-y-auto lg:top-1/2 lg:-translate-y-1/2 lg:translate-x-0 lg:border-l-0 lg:border-t",
              !isOpen && "border-dashed",
            )}
          />
          {isMoving &&
            [0, 1, 2].map((index) => (
              <span
                key={index}
                className="absolute left-0 top-0 size-1.5 animate-travel rounded-[2px] bg-[#257de0] motion-reduce:hidden dark:bg-[#338ced]"
                style={{ animationDelay: `${index * -0.6}s` }}
              />
            ))}
        </div>
        <LuArrowDown
          aria-hidden
          className="-mt-1.5 size-4 text-muted-foreground lg:hidden"
        />
        <LuArrowRight
          aria-hidden
          className="-ml-1.5 hidden size-4 text-muted-foreground lg:block"
        />
      </div>
      {!isOff && (
        <span
          className={cn("text-balance", isMoving && "text-primary-variant")}
        >
          {days > 0
            ? t("secondDisk.after", { count: days })
            : t("secondDisk.afterHours")}
        </span>
      )}
    </div>
  );
}
