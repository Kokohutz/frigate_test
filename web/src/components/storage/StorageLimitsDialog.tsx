import { FormEvent, useId, useState } from "react";
import axios from "axios";
import { Trans, useTranslation } from "react-i18next";
import { LuTriangleAlert } from "react-icons/lu";
import { toast } from "sonner";
import { mutate } from "swr";
import ActivityIndicator from "@/components/indicators/activity-indicator";
import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { RadioGroup, RadioGroupItem } from "@/components/ui/radio-group";
import {
  MIB_PER_GB,
  getCamerasWithOwnDays,
  getDailySize,
} from "@/lib/storageLimit";
import { FrigateConfig } from "@/types/frigateConfig";
import { CameraStorage, FrigateStats } from "@/types/stats";
import { getShortUnitSize } from "@/utils/storageUtil";

const RECORDINGS = "/media/frigate/recordings";

const NUMBER_INPUT =
  "w-24 text-right tabular-nums [appearance:textfield] [&::-webkit-inner-spin-button]:appearance-none [&::-webkit-outer-spin-button]:appearance-none";
const RADIO =
  "border-primary-variant text-selected data-[state=checked]:border-selected";

type StorageLimitsDialogProps = {
  isOpen: boolean;
  setIsOpen: (isOpen: boolean) => void;
  config: FrigateConfig;
  stats: FrigateStats;
  cameras: CameraStorage;
};

/** For how many days footage is kept, and how much room it may take. */
export default function StorageLimitsDialog(props: StorageLimitsDialogProps) {
  const { t } = useTranslation(["views/system"]);

  return (
    <Dialog open={props.isOpen} onOpenChange={props.setIsOpen}>
      <DialogContent className="scrollbar-container max-h-[90dvh] overflow-y-auto sm:max-w-md">
        <DialogHeader>
          <DialogTitle>{t("storage.limits.title")}</DialogTitle>
          <DialogDescription>
            {t("storage.limits.description")}
          </DialogDescription>
        </DialogHeader>
        {/* begins with the current settings every time */}
        <LimitsForm {...props} />
      </DialogContent>
    </Dialog>
  );
}

function LimitsForm({
  setIsOpen,
  config,
  stats,
  cameras,
}: StorageLimitsDialogProps) {
  const { t, i18n } = useTranslation(["views/system"]);
  const id = useId();
  const disk = stats.service.storage[RECORDINGS];
  const usedByRecordings = Object.values(cameras).reduce(
    (sum, camera) => sum + camera.usage,
    0,
  );
  const used = usedByRecordings + (stats.service.other_files_size ?? 0);

  const [daysText, setDaysText] = useState(
    String(config.record.continuous?.days ?? 0),
  );
  const [hasLimit, setHasLimit] = useState(!!config.record.max_gb);
  const [limitText, setLimitText] = useState(() =>
    String(config.record.max_gb ?? getSuggestion(disk?.total ?? 0)),
  );
  const [isSaving, setIsSaving] = useState(false);

  const days = daysText.trim() === "" ? NaN : Number(daysText);
  const areDaysValid = Number.isFinite(days) && days >= 0;
  const limit = Number(limitText);
  const isLimitValid = !hasLimit || (Number.isInteger(limit) && limit >= 1);
  const limitSize = hasLimit && isLimitValid ? limit * MIB_PER_GB : null;
  // only recordings can go
  const excess = limitSize ? Math.min(used - limitSize, usedByRecordings) : 0;
  const isDeleting = excess >= MIB_PER_GB / 10;
  const ownDays = getCamerasWithOwnDays(config);
  const size = (value: number) => getShortUnitSize(value, i18n.language);

  const save = async (event: FormEvent) => {
    event.preventDefault();

    if (!areDaysValid || !isLimitValid || isSaving) {
      return;
    }

    setIsSaving(true);

    try {
      await axios.put("config/set", {
        requires_restart: 0,
        update_topic: "config/cameras/*/record",
        config_data: {
          record: {
            continuous: { days },
            // an empty text removes it
            max_gb: hasLimit ? limit : "",
          },
        },
      });
      await mutate("config");
      toast.success(t("storage.limits.saved"), { position: "top-center" });
      setIsOpen(false);
    } catch (error) {
      const message = axios.isAxiosError(error)
        ? error.response?.data?.message || error.message
        : String(error);
      toast.error(t("storage.limits.failed", { message }), {
        position: "top-center",
      });
      setIsSaving(false);
    }
  };

  return (
    <form className="flex flex-col gap-6" onSubmit={save} noValidate>
      <div className="flex flex-col gap-1.5">
        <div className="flex items-center justify-between gap-3">
          <Label htmlFor={`${id}-days`}>{t("storage.limits.keepFor")}</Label>
          <span className="flex items-center gap-2 text-sm">
            <Input
              id={`${id}-days`}
              type="number"
              inputMode="decimal"
              min={0}
              step="any"
              className={NUMBER_INPUT}
              value={daysText}
              aria-invalid={!areDaysValid}
              aria-describedby={`${id}-days-hint`}
              onChange={(event) => setDaysText(event.target.value)}
            />
            <span className="w-10">
              {t("storage.limits.daysUnit", {
                count: areDaysValid ? days : 0,
              })}
            </span>
          </span>
        </div>
        <p
          id={`${id}-days-hint`}
          className={
            areDaysValid
              ? "text-xs text-muted-foreground"
              : "text-xs text-danger"
          }
        >
          {areDaysValid
            ? t("storage.limits.daysHint")
            : t("storage.limits.enterDays")}
          {ownDays.length > 0 && (
            <>
              {" "}
              {t("storage.limits.ownDays", {
                cameras: new Intl.ListFormat(i18n.language).format(ownDays),
              })}
            </>
          )}
        </p>
      </div>

      <div className="flex flex-col gap-1.5">
        <Label id={`${id}-limit`}>{t("storage.limits.useAtMost")}</Label>
        <RadioGroup
          aria-labelledby={`${id}-limit`}
          value={hasLimit ? "limit" : "disk"}
          onValueChange={(value) => setHasLimit(value === "limit")}
          className="gap-0"
        >
          <div className="flex h-10 items-center gap-2">
            <RadioGroupItem id={`${id}-disk`} value="disk" className={RADIO} />
            <Label htmlFor={`${id}-disk`} className="flex-1 cursor-pointer">
              {t("storage.limits.wholeDisk")}
              {disk && (
                <span className="ml-1.5 font-normal text-muted-foreground">
                  {size(disk.total)}
                </span>
              )}
            </Label>
          </div>
          <div className="flex h-10 items-center gap-2">
            <RadioGroupItem id={`${id}-set`} value="limit" className={RADIO} />
            <Label htmlFor={`${id}-set`} className="flex-1 cursor-pointer">
              {t("storage.limits.setLimit")}
            </Label>
            <span className="flex items-center gap-2 text-sm">
              <Input
                type="number"
                inputMode="numeric"
                min={1}
                className={NUMBER_INPUT}
                value={limitText}
                aria-label={t("storage.limits.useAtMost")}
                aria-invalid={!isLimitValid}
                aria-describedby={`${id}-limit-hint`}
                onFocus={() => setHasLimit(true)}
                onChange={(event) => setLimitText(event.target.value)}
              />
              <span className="w-10">GB</span>
            </span>
          </div>
        </RadioGroup>
        <p
          id={`${id}-limit-hint`}
          className={
            isLimitValid
              ? "text-xs text-muted-foreground"
              : "text-xs text-danger"
          }
        >
          {isLimitValid
            ? t("storage.limits.limitHint")
            : t("storage.limits.enterLimit")}
        </p>
      </div>

      <div className="flex flex-col gap-2 text-sm" aria-live="polite">
        {areDaysValid && isLimitValid && (
          <Estimate
            daily={getDailySize(cameras)}
            room={getRoom({ limitSize, disk, stats, usedByRecordings })}
            days={days}
            size={size}
          />
        )}
        {!!limitSize && !!disk && limitSize > disk.total && (
          <p className="text-muted-foreground">
            {t("storage.limits.moreThanDisk", { size: size(disk.total) })}
          </p>
        )}
        {isDeleting && (
          <p className="flex items-start gap-2 text-danger">
            <LuTriangleAlert aria-hidden className="mt-0.5 size-4 shrink-0" />
            <span>
              <Trans
                ns="views/system"
                i18nKey="storage.limits.willDelete"
                values={{ used: size(used), size: size(excess) }}
              />
            </span>
          </p>
        )}
      </div>

      <DialogFooter className="gap-2 sm:space-x-0">
        <Button type="button" onClick={() => setIsOpen(false)}>
          {t("button.cancel", { ns: "common" })}
        </Button>
        <Button
          type="submit"
          variant={isDeleting ? "destructive" : "select"}
          className={isDeleting ? "text-white" : undefined}
          disabled={!areDaysValid || !isLimitValid || isSaving}
        >
          {isSaving && <ActivityIndicator className="mr-2 size-4" size={16} />}
          {isDeleting
            ? t("storage.limits.saveAndDelete")
            : t("storage.limits.save")}
        </Button>
      </DialogFooter>
    </form>
  );
}

type EstimateProps = {
  daily: number;
  room: number;
  days: number;
  size: (value: number) => string;
};

/** For how long the room lasts, if the cameras go on like this. */
function Estimate({ daily, room, days, size }: EstimateProps) {
  const { t } = useTranslation(["views/system"]);

  if (daily <= 0) {
    // nothing recorded yet, or nothing records any more
    return null;
  }

  const lasts = room / daily;

  return (
    <p>
      {lasts < 1
        ? t("storage.limits.estimateShort", { size: size(daily) })
        : t("storage.limits.estimate", {
            size: size(daily),
            count: Math.floor(lasts),
          })}{" "}
      {days > 0 && (
        <span className="text-muted-foreground">
          {lasts < days
            ? t("storage.limits.isNotEnough")
            : t("storage.limits.isEnough")}
        </span>
      )}
    </p>
  );
}

type RoomOptions = {
  limitSize: number | null;
  disk?: { free: number };
  stats: FrigateStats;
  usedByRecordings: number;
};

/** How much recordings can take in the end, in MiB. */
function getRoom({ limitSize, disk, stats, usedByRecordings }: RoomOptions) {
  const onDisk = (disk?.free ?? 0) + usedByRecordings;

  return limitSize
    ? Math.min(
        Math.max(0, limitSize - (stats.service.other_files_size ?? 0)),
        onDisk,
      )
    : onDisk;
}

/** Half of the disk, as a round number. */
function getSuggestion(total: number): number {
  const half = total / MIB_PER_GB / 2;
  const step = half > 1000 ? 500 : half > 200 ? 100 : half > 20 ? 10 : 1;
  return Math.max(1, Math.floor(half / step) * step);
}
