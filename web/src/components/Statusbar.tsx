import { StatusMessage } from "@/context/statusbar-context";
import { useAutoFrigateStats } from "@/hooks/use-stats";
import useStatusMessages from "@/hooks/use-status-messages";
import StatusMessageList, {
  StatusMessageItem,
} from "@/components/StatusMessageList";
import {
  Popover,
  PopoverContent,
  PopoverTrigger,
} from "@/components/ui/popover";
import DeviceDetectionChip from "@/components/detection/DeviceDetectionChip";
import StatusBarNotices from "@/components/health/StatusBarNotices";
import { cn } from "@/lib/utils";
import type { ProfilesApiResponse } from "@/types/profile";
import { getProfileColor } from "@/utils/profileColors";
import { getUnitSize } from "@/utils/storageUtil";
import { useIsAdmin } from "@/hooks/use-is-admin";
import { useServerHelp } from "@/hooks/use-server-help";
import { useContext, useMemo, useState } from "react";
import { AuthContext } from "@/context/auth-context";
import { useTranslation } from "react-i18next";
import useSWR from "swr";

import { FaCheck } from "react-icons/fa";
import { MdCircle } from "react-icons/md";
import { Link, useLocation } from "react-router-dom";

export default function Statusbar() {
  const { t } = useTranslation(["views/system"]);
  const isAdmin = useIsAdmin();
  // the role is unknown until the profile loads; don't fetch admin-only
  // notices for what may turn out to be a viewer
  const { auth } = useContext(AuthContext);

  const messages = useStatusMessages();

  const stats = useAutoFrigateStats();

  const cpuPercent = useMemo(() => {
    const systemCpu = stats?.cpu_usages["frigate.full_system"]?.cpu;

    if (!systemCpu || systemCpu == "0.0") {
      return null;
    }

    return parseInt(systemCpu);
  }, [stats]);

  const memPercent = useMemo(() => {
    const systemMem = stats?.cpu_usages?.["frigate.full_system"]?.mem;
    if (!systemMem) return null;
    const mem = parseInt(systemMem);
    return isNaN(mem) ? null : mem;
  }, [stats]);

  const storageInfo = useMemo(() => {
    const recordings = stats?.service?.storage?.["/media/frigate/recordings"];
    // backend reports storage values in MiB (bytes / 2^20); the stats entry
    // is an empty object when the path could not be read
    if (
      !recordings ||
      typeof recordings.total !== "number" ||
      typeof recordings.used !== "number" ||
      typeof recordings.free !== "number"
    )
      return null;
    const usedPct =
      recordings.total > 0
        ? Math.round((recordings.used / recordings.total) * 100)
        : 0;
    const free = getUnitSize(recordings.free);
    return { usedPct, free };
  }, [stats]);

  const uptimeStr = useMemo(() => {
    const sec = stats?.service?.uptime;
    if (!sec) return null;
    if (sec < 3600) return `${Math.floor(sec / 60)}m`;
    if (sec < 86400)
      return `${Math.floor(sec / 3600)}h ${Math.floor((sec % 3600) / 60)}m`;
    return `${Math.floor(sec / 86400)}d ${Math.floor((sec % 86400) / 3600)}h`;
  }, [stats]);

  const isLivePage = useLocation().pathname === "/";
  const { isConnected: isHelping } = useServerHelp();

  const { data: profilesData } = useSWR<ProfilesApiResponse>("profiles");

  const activeProfile = useMemo(() => {
    if (!profilesData?.active_profile || !profilesData.profiles) return null;
    const info = profilesData.profiles.find(
      (p) => p.name === profilesData.active_profile,
    );
    const allNames = profilesData.profiles.map((p) => p.name).sort();
    return {
      name: profilesData.active_profile,
      friendlyName: info?.friendly_name ?? profilesData.active_profile,
      color: getProfileColor(profilesData.active_profile, allNames),
    };
  }, [profilesData]);

  return (
    <div className="absolute bottom-0 left-0 right-0 z-10 flex h-8 w-full items-center justify-between gap-4 border-t border-secondary-highlight bg-background_alt px-4 dark:text-secondary-foreground">
      {/* What doesn't fit wraps to a second line that nobody sees, so that nothing
          is cut in half. The first ones are the most important ones. */}
      <div className="flex h-full min-w-0 flex-1 flex-wrap content-start gap-x-2 overflow-hidden whitespace-nowrap [&>*]:h-full [&>a>div]:h-full">
        {cpuPercent && (
          <Link to="/system#tuneUp">
            <div className="flex cursor-pointer items-center gap-2 text-sm hover:underline">
              <MdCircle
                className={`size-2 ${
                  cpuPercent < 50
                    ? "text-success"
                    : cpuPercent < 80
                      ? "text-orange-400"
                      : "text-danger"
                }`}
              />
              CPU {cpuPercent}%
            </div>
          </Link>
        )}
        {memPercent !== null && (
          <Link to="/system#general">
            <div className="flex cursor-pointer items-center gap-2 text-sm hover:underline">
              <MdCircle
                className={`size-2 ${
                  memPercent < 60
                    ? "text-success"
                    : memPercent < 85
                      ? "text-orange-400"
                      : "text-danger"
                }`}
              />
              {t("stats.statusbar.ram", { percent: memPercent })}
            </div>
          </Link>
        )}
        {storageInfo !== null && (
          <Link to="/system#storage">
            <div className="flex cursor-pointer items-center gap-2 text-sm hover:underline">
              <MdCircle
                className={`size-2 ${
                  storageInfo.usedPct < 70
                    ? "text-success"
                    : storageInfo.usedPct < 90
                      ? "text-orange-400"
                      : "text-danger"
                }`}
              />
              {t("stats.statusbar.disk", {
                percent: storageInfo.usedPct,
                free: storageInfo.free,
              })}
            </div>
          </Link>
        )}
        {uptimeStr && (
          <div className="flex items-center gap-2 text-sm text-muted-foreground max-lg:hidden">
            {t("stats.statusbar.uptime", { uptime: uptimeStr })}
          </div>
        )}
        {Object.entries(stats?.gpu_usages || {}).map(([name, stats]) => {
          if (name == "error-gpu") {
            return;
          }

          let gpuTitle;
          switch (name) {
            case "amd-vaapi":
              gpuTitle = "AMD GPU";
              break;
            case "intel-gpu":
              gpuTitle = "Intel GPU";
              break;
            case "rockchip":
              gpuTitle = "Rockchip GPU";
              break;
            default:
              gpuTitle = name;
              break;
          }

          const gpu = parseInt(stats.gpu);

          if (isNaN(gpu)) {
            return;
          }

          return (
            <Link key={name} to="/system#general">
              {" "}
              <div
                key={name}
                className="flex cursor-pointer items-center gap-2 text-sm hover:underline"
              >
                <MdCircle
                  className={`size-2 ${
                    gpu < 50
                      ? "text-success"
                      : gpu < 80
                        ? "text-orange-400"
                        : "text-danger"
                  }`}
                />
                {gpuTitle} {gpu}%
              </div>
            </Link>
          );
        })}
        {(isLivePage || isHelping) && (
          <DeviceDetectionChip variant="statusbar" />
        )}
        {activeProfile &&
          (isAdmin ? (
            <Link to="/settings?page=profiles">
              <div className="flex cursor-pointer items-center gap-2 text-sm hover:underline">
                <span
                  className={cn(
                    "size-2 shrink-0 rounded-full",
                    activeProfile.color.dot,
                  )}
                />
                <span className="max-w-[150px] truncate">
                  {activeProfile.friendlyName}
                </span>
              </div>
            </Link>
          ) : (
            <div className="flex items-center gap-2 text-sm">
              <span
                className={cn(
                  "size-2 shrink-0 rounded-full",
                  activeProfile.color.dot,
                )}
              />
              <span className="max-w-[150px] truncate">
                {activeProfile.friendlyName}
              </span>
            </div>
          ))}
      </div>
      <div className="no-scrollbar flex h-full max-w-[50%] shrink-0 items-center gap-2 overflow-hidden whitespace-nowrap max-sm:max-w-[65%]">
        {!isAdmin ? null : messages.length === 0 ? (
          <Link to="/system#health" className="flex items-center gap-2 text-sm">
            <FaCheck className="size-3 shrink-0 text-green-500" />
            <span className="max-lg:sr-only">{t("stats.healthy")}</span>
          </Link>
        ) : messages.length === 1 ? (
          <StatusMessageItem
            message={messages[0]}
            className="min-w-0 [&>span]:truncate"
          />
        ) : (
          <StatusMessagesPopover messages={messages} />
        )}
        {isAdmin && !auth.isLoading && <StatusBarNotices />}
      </div>
    </div>
  );
}

type StatusMessagesPopoverProps = {
  messages: StatusMessage[];
};

/** The most severe message and a count of the rest, which open the full list. */
function StatusMessagesPopover({ messages }: StatusMessagesPopoverProps) {
  const { t } = useTranslation(["views/system"]);
  const [open, setOpen] = useState(false);
  const [first, ...rest] = messages;

  return (
    <Popover open={open} onOpenChange={setOpen}>
      <PopoverTrigger asChild>
        <button
          type="button"
          className="flex min-w-0 items-center gap-2 text-sm hover:underline"
        >
          <StatusMessageItem
            message={{ ...first, link: undefined }}
            className="min-w-0 [&>span]:truncate"
          />
          <span className="shrink-0 rounded-full bg-secondary px-1.5 text-xs text-secondary-foreground">
            {t("stats.moreMessages", { count: rest.length })}
          </span>
        </button>
      </PopoverTrigger>
      <PopoverContent side="top" align="end" className="w-auto max-w-md">
        <StatusMessageList
          messages={messages}
          onNavigate={() => setOpen(false)}
        />
      </PopoverContent>
    </Popover>
  );
}
