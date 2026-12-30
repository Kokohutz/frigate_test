import axios, { isAxiosError } from "axios";
import { formatDistance } from "date-fns";
import { ReactNode, useEffect, useId, useState } from "react";
import { useTranslation } from "react-i18next";
import { LuCircleCheck, LuTriangleAlert } from "react-icons/lu";
import useSWR from "swr";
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
import { Label } from "@/components/ui/label";
import { Progress } from "@/components/ui/progress";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import {
  HistoryJob,
  HistoryPlan,
  isMoving,
  KeptThing,
  useCameraHistory,
} from "@/hooks/use-camera-history";
import { resolveCameraName } from "@/hooks/use-camera-friendly-name";
import { useDateLocale } from "@/hooks/use-date-locale";
import { FrigateConfig } from "@/types/frigateConfig";
import { formatUnixTimestampToDateTime } from "@/utils/dateUtil";
import { getShortUnitSize } from "@/utils/storageUtil";

type MoveHistoryDialogProps = {
  isOpen: boolean;
  /** The cameras that can get a history. */
  cameras: string[];
  onClose: () => void;
  onDeleteCamera: () => void;
};

/** Moves everything of an old camera into the history of the one that replaces it. */
export default function MoveHistoryDialog({
  isOpen,
  cameras,
  onClose,
  onDeleteCamera,
}: MoveHistoryDialogProps) {
  const { t } = useTranslation(["views/settings", "common"]);
  const { data: config } = useSWR<FrigateConfig>("config");
  const { data: history, mutate } = useCameraHistory();
  const [source, setSource] = useState("");
  const [target, setTarget] = useState("");
  const [error, setError] = useState<string>();
  const [isSending, setIsSending] = useState(false);
  // a history that has moved before the dialog was opened is of no interest
  const [followed, setFollowed] = useState<string>();
  const job = history?.job;
  const isRunning = isMoving(job);

  useEffect(() => {
    if (isOpen && isRunning) {
      setFollowed(job?.id);
    }
  }, [isOpen, isRunning, job?.id]);

  const close = () => {
    setFollowed(undefined);
    setSource("");
    setTarget("");
    setError(undefined);
    onClose();
  };

  const nameOf = (id: string) => {
    const camera = resolveCameraName(config, id);
    return id in (config?.cameras ?? {})
      ? camera
      : t("cameraManagement.history.removed", { camera });
  };

  const send = async (path: string, body?: object) => {
    setIsSending(true);
    setError(undefined);

    try {
      await axios.post(`camera_history/${path}`, body);
    } catch (error) {
      const answer = isAxiosError(error) ? error.response?.data : null;
      setError(answer?.detail ?? answer?.message ?? String(error));
    }

    await mutate();
    setIsSending(false);
  };

  const shown = job && (isRunning || job.id === followed) ? job : null;

  return (
    <Dialog open={isOpen} onOpenChange={(open) => !open && close()}>
      <DialogContent className="scrollbar-container max-h-[90dvh] overflow-y-auto sm:max-w-lg">
        <DialogHeader>
          <DialogTitle>{t("cameraManagement.history.title")}</DialogTitle>
          <DialogDescription>
            {shown
              ? t("cameraManagement.history.fromTo", {
                  source: nameOf(shown.source_camera),
                  target: nameOf(shown.target_camera),
                })
              : t("cameraManagement.history.description")}
          </DialogDescription>
        </DialogHeader>
        {shown ? (
          <JobView job={shown} nameOf={nameOf} />
        ) : (
          <div className="space-y-4">
            <div className="grid gap-4 sm:grid-cols-2">
              <CameraSelect
                label={t("cameraManagement.history.from")}
                cameras={history?.cameras.map(({ name }) => name) ?? []}
                value={source}
                nameOf={nameOf}
                onChange={(camera) => {
                  setSource(camera);
                  setTarget(target === camera ? "" : target);
                }}
              />
              <CameraSelect
                label={t("cameraManagement.history.to")}
                cameras={cameras.filter((camera) => camera !== source)}
                value={target}
                nameOf={nameOf}
                onChange={setTarget}
              />
            </div>
            {history?.cameras.length === 0 && (
              <p className="text-sm text-muted-foreground">
                {t("cameraManagement.history.noHistory")}
              </p>
            )}
            {source && target && (
              <PlanView
                key={`${source} ${target}`}
                source={source}
                target={target}
                nameOf={nameOf}
              />
            )}
          </div>
        )}
        {error && (
          <p role="alert" className="text-sm text-danger">
            {error}
          </p>
        )}
        <DialogFooter className="gap-2 sm:space-x-0">
          {shown && isRunning && (
            <>
              <Button disabled={isSending} onClick={() => void send("cancel")}>
                {t("cameraManagement.history.stop")}
              </Button>
              <Button variant="select" onClick={close}>
                {t("button.close", { ns: "common" })}
              </Button>
            </>
          )}
          {shown && !isRunning && (
            <>
              {shown.status === "success" &&
                shown.source_camera in (config?.cameras ?? {}) && (
                  <Button
                    onClick={() => {
                      close();
                      onDeleteCamera();
                    }}
                  >
                    {t("cameraManagement.history.deleteOld")}
                  </Button>
                )}
              {shown.status !== "success" && (
                <Button
                  disabled={isSending}
                  onClick={() =>
                    void send("move", {
                      source: shown.source_camera,
                      target: shown.target_camera,
                    })
                  }
                >
                  {shown.status === "cancelled"
                    ? t("cameraManagement.history.rest")
                    : t("cameraManagement.history.again")}
                </Button>
              )}
              <Button variant="select" onClick={close}>
                {t("button.done", { ns: "common" })}
              </Button>
            </>
          )}
          {!shown && (
            <>
              <Button onClick={close}>
                {t("button.cancel", { ns: "common" })}
              </Button>
              <MoveButton
                source={source}
                target={target}
                isSending={isSending}
                onClick={() => void send("move", { source, target })}
              />
            </>
          )}
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}

type CameraSelectProps = {
  label: string;
  cameras: string[];
  value: string;
  nameOf: (camera: string) => string;
  onChange: (camera: string) => void;
};

function CameraSelect({
  label,
  cameras,
  value,
  nameOf,
  onChange,
}: CameraSelectProps) {
  const { t } = useTranslation(["views/settings"]);
  const id = useId();

  return (
    <div className="min-w-0 space-y-1.5">
      <Label htmlFor={id}>{label}</Label>
      <Select
        value={value}
        onValueChange={onChange}
        disabled={cameras.length === 0}
      >
        <SelectTrigger id={id}>
          <SelectValue placeholder={t("cameraManagement.history.choose")} />
        </SelectTrigger>
        <SelectContent>
          {cameras.map((camera) => (
            <SelectItem key={camera} value={camera}>
              {nameOf(camera)}
            </SelectItem>
          ))}
        </SelectContent>
      </Select>
    </div>
  );
}

const planOf = (source: string, target: string) =>
  source && target ? ["camera_history/plan", { source, target }] : null;

const hasSomething = (plan?: HistoryPlan) =>
  !!plan && plan.recordings + plan.objects + plan.reviews + plan.exports > 0;

/** It counts anew each time, as the old camera may still record. */
const PLAN_OPTIONS = { revalidateOnFocus: false, dedupingInterval: 0 };

type MoveButtonProps = {
  source: string;
  target: string;
  isSending: boolean;
  onClick: () => void;
};

function MoveButton({ source, target, isSending, onClick }: MoveButtonProps) {
  const { t } = useTranslation(["views/settings"]);
  const { data: plan } = useSWR<HistoryPlan>(planOf(source, target), {
    ...PLAN_OPTIONS,
    revalidateOnMount: false,
  });

  return (
    <Button
      variant="select"
      disabled={isSending || !hasSomething(plan)}
      onClick={onClick}
    >
      {isSending && <ActivityIndicator className="mr-2" size={16} />}
      {t("cameraManagement.history.button")}
    </Button>
  );
}

type PlanViewProps = {
  source: string;
  target: string;
  nameOf: (camera: string) => string;
};

function PlanView({ source, target, nameOf }: PlanViewProps) {
  const { t, i18n } = useTranslation(["views/settings"]);
  const locale = useDateLocale();
  const { data: config } = useSWR<FrigateConfig>("config");
  const { data: plan, error } = useSWR<HistoryPlan>(
    planOf(source, target),
    PLAN_OPTIONS,
  );
  const names = { source: nameOf(source), target: nameOf(target) };

  if (error) {
    return (
      <p role="alert" className="text-sm text-danger">
        {t("cameraManagement.history.planFailed")}
      </p>
    );
  }

  if (!plan) {
    return (
      <div className="flex items-center gap-2 text-sm text-muted-foreground">
        <ActivityIndicator size={16} />
        {t("cameraManagement.history.counting")}
      </div>
    );
  }

  const day = (time: number) =>
    formatUnixTimestampToDateTime(time, {
      timezone: config?.ui.timezone,
      date_format: "PP",
      locale,
    });
  const size = getShortUnitSize(plan.size, i18n.language);
  const start = plan.start && day(plan.start);
  const end = plan.end && day(plan.end);
  const shorter = Object.entries(plan.shorter) as [
    KeptThing,
    [number, number],
  ][];

  return (
    <div className="space-y-4 text-sm" aria-live="polite">
      {hasSomething(plan) ? (
        <div className="space-y-1.5">
          <h3 className="font-medium">{t("cameraManagement.history.moves")}</h3>
          <ul className="list-disc space-y-1 pl-5 text-muted-foreground">
            {plan.recordings > 0 && (
              <li>
                {start === end
                  ? t("cameraManagement.history.footageOfDay", {
                      size,
                      day: start,
                    })
                  : t("cameraManagement.history.footage", { size, start, end })}
              </li>
            )}
            {(["objects", "reviews", "exports"] as const)
              .filter((kind) => plan[kind] > 0)
              .map((kind) => (
                <li key={kind}>
                  {t(`cameraManagement.history.${kind}`, {
                    count: plan[kind],
                  })}
                </li>
              ))}
          </ul>
        </div>
      ) : (
        <p>{t("cameraManagement.history.nothing", names)}</p>
      )}
      {shorter.length > 0 && hasSomething(plan) && (
        <Note isWarning>
          <p>{t("cameraManagement.history.shorter", names)}</p>
          <ul className="mt-1 list-disc pl-5">
            {shorter.map(([kind, [there, here]]) => (
              <li key={kind}>
                {t(`cameraManagement.history.kept.${kind}`, { there, here })}
              </li>
            ))}
          </ul>
        </Note>
      )}
      {plan.is_recording && (
        <Note>{t("cameraManagement.history.recording", names)}</Note>
      )}
      {plan.staying > 0 && (
        <Note>
          {t("cameraManagement.history.staying", {
            ...names,
            duration: formatDistance(0, plan.staying * 1000, { locale }),
          })}
        </Note>
      )}
      {plan.unreachable > 0 && (
        <Note isWarning>
          {t("cameraManagement.history.unreachable", {
            count: plan.unreachable,
          })}
        </Note>
      )}
    </div>
  );
}

type NoteProps = { isWarning?: boolean; children: ReactNode };

function Note({ isWarning = false, children }: NoteProps) {
  return (
    <div className="flex gap-2 text-pretty">
      {isWarning && (
        <LuTriangleAlert className="mt-0.5 size-4 shrink-0 text-warning" />
      )}
      <div className="min-w-0 text-muted-foreground">{children}</div>
    </div>
  );
}

type JobViewProps = { job: HistoryJob; nameOf: (camera: string) => string };

function JobView({ job, nameOf }: JobViewProps) {
  const { t, i18n } = useTranslation(["views/settings"]);
  const names = {
    source: nameOf(job.source_camera),
    target: nameOf(job.target_camera),
  };

  if (isMoving(job)) {
    return (
      <div className="space-y-2 text-sm">
        <div className="flex items-center gap-3">
          <Progress
            aria-label={t("cameraManagement.history.title")}
            className="h-2"
            value={job.progress * 100}
          />
          <span className="tabular-nums">
            {job.progress.toLocaleString(i18n.language, {
              style: "percent",
              maximumFractionDigits: 0,
            })}
          </span>
        </div>
        <p className="text-muted-foreground">
          {t("cameraManagement.history.meanwhile")}
        </p>
      </div>
    );
  }

  return (
    <div role="status" className="flex gap-2 text-pretty text-sm">
      {job.status === "success" ? (
        <LuCircleCheck className="mt-0.5 size-4 shrink-0 text-success" />
      ) : (
        <LuTriangleAlert className="mt-0.5 size-4 shrink-0 text-warning" />
      )}
      <div className="min-w-0 space-y-1.5">
        <p>
          {job.status === "failed"
            ? t("cameraManagement.history.failed", {
                message: job.error_message,
              })
            : t(`cameraManagement.history.${job.status}`, names)}
        </p>
        {job.skipped > 0 && (
          <p className="text-muted-foreground">
            {t("cameraManagement.history.skipped", {
              ...names,
              count: job.skipped,
            })}
          </p>
        )}
      </div>
    </div>
  );
}
