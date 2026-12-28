import { useState } from "react";
import { useTranslation } from "react-i18next";
import { LuPencil, LuTriangleAlert } from "react-icons/lu";
import StorageLimitsDialog from "@/components/storage/StorageLimitsDialog";
import { Button } from "@/components/ui/button";
import { MIB_PER_GB } from "@/lib/storageLimit";
import { FrigateConfig } from "@/types/frigateConfig";
import { CameraStorage, FrigateStats } from "@/types/stats";
import { getShortUnitSize } from "@/utils/storageUtil";

type StorageLimitsProps = {
  config: FrigateConfig;
  stats: FrigateStats;
  cameras: CameraStorage;
};

/** Says how much footage is kept, and lets admins change it. */
export default function StorageLimits({
  config,
  stats,
  cameras,
}: StorageLimitsProps) {
  const { t, i18n } = useTranslation(["views/system"]);
  const [isOpen, setIsOpen] = useState(false);
  const days = config.record.continuous?.days ?? 0;
  const limit = config.record.max_gb;
  const isOff = Object.values(config.cameras).every(
    (camera) => !camera.record.enabled,
  );

  return (
    <section
      aria-label={t("storage.limits.title")}
      className="mt-4 flex flex-col gap-3 rounded-lg bg-background_alt p-2.5 md:rounded-2xl"
    >
      <div className="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
        <div className="flex min-w-0 max-w-[70ch] flex-col gap-1">
          <p>
            {isOff
              ? t("storage.limits.isOff")
              : days > 0
                ? t("storage.limits.days", { count: days })
                : t("storage.limits.noDays")}
          </p>
          <p className="text-sm text-muted-foreground">
            {limit
              ? t("storage.limits.limit", {
                  size: getShortUnitSize(limit * MIB_PER_GB, i18n.language),
                })
              : t("storage.limits.noLimit")}
          </p>
        </div>
        <Button
          className="shrink-0 gap-2 self-start sm:self-center"
          onClick={() => setIsOpen(true)}
        >
          <LuPencil aria-hidden className="size-4" />
          {t("storage.limits.change")}
        </Button>
      </div>
      {!!limit && stats.service.storage_limit_too_small && (
        <p className="flex items-start gap-2 text-sm text-danger" role="status">
          <LuTriangleAlert aria-hidden className="mt-0.5 size-4 shrink-0" />
          {t("storage.limits.tooSmall")}
        </p>
      )}
      <StorageLimitsDialog
        isOpen={isOpen}
        setIsOpen={setIsOpen}
        config={config}
        stats={stats}
        cameras={cameras}
      />
    </section>
  );
}
