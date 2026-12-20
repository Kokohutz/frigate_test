import { useCallback, useEffect, useRef, useState } from "react";
import useSWR from "swr";
import axios from "axios";
import { toast } from "sonner";
import { useTranslation } from "react-i18next";
import { Button, buttonVariants } from "@/components/ui/button";
import { Progress } from "@/components/ui/progress";
import { Badge } from "@/components/ui/badge";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import ActivityIndicator from "@/components/indicators/activity-indicator";
import SettingsPage, {
  SettingsGroup,
} from "@/components/settings/SettingsPage";
import { LuUpload, LuDownload, LuFile, LuX } from "react-icons/lu";
import { cn } from "@/lib/utils";

type TargetFormat =
  | "onnx"
  | "tflite"
  | "tflite_edgetpu"
  | "tensorrt"
  | "openvino"
  | "rknn"
  | "hailo";

type SourceFormat =
  | "pytorch"
  | "onnx"
  | "tf_saved"
  | "keras_h5"
  | "tflite"
  | "tensorrt"
  | "unknown";

type ConversionJob = {
  job_id: string;
  source_filename: string;
  source_format: SourceFormat;
  target_format: TargetFormat;
  status: "pending" | "running" | "done" | "error";
  progress: number;
  message: string;
  output_path: string | null;
  log_lines: string[];
};

type TargetsResponse = {
  targets: TargetFormat[];
  sources: SourceFormat[];
  detector_suggestions: Record<string, TargetFormat>;
};

const NOTE_TARGETS: TargetFormat[] = [
  "tflite_edgetpu",
  "tensorrt",
  "openvino",
  "rknn",
  "hailo",
];

const ACCEPT = ".pt,.pth,.onnx,.tflite,.h5,.pb,.engine,.plan";

export default function ModelConverterView() {
  const { t } = useTranslation(["views/settings"]);

  useEffect(() => {
    document.title = t("documentTitle.modelConverter");
  }, [t]);

  const { data: targetsInfo } = useSWR<TargetsResponse>("models/targets");

  const [file, setFile] = useState<File | null>(null);
  const [target, setTarget] = useState<TargetFormat | "">("");
  const [activeJob, setActiveJob] = useState<ConversionJob | null>(null);
  const [submitting, setSubmitting] = useState(false);
  const [dragging, setDragging] = useState(false);
  const pollRef = useRef<number | null>(null);
  const fileInputRef = useRef<HTMLInputElement | null>(null);

  // Auto-suggest target from the first configured detector.
  useEffect(() => {
    if (target || !targetsInfo) return;
    const firstSuggestion = Object.values(
      targetsInfo.detector_suggestions ?? {},
    )[0];
    if (firstSuggestion) setTarget(firstSuggestion);
  }, [targetsInfo, target]);

  // Poll job status.
  useEffect(() => {
    if (
      !activeJob ||
      activeJob.status === "done" ||
      activeJob.status === "error"
    ) {
      if (pollRef.current) {
        window.clearInterval(pollRef.current);
        pollRef.current = null;
      }
      return;
    }
    if (pollRef.current) return;
    pollRef.current = window.setInterval(async () => {
      try {
        const res = await axios.get(`models/jobs/${activeJob.job_id}`);
        if (res.data?.job) {
          setActiveJob(res.data.job);
        }
      } catch {
        // job may have been GC'd; stop polling
        if (pollRef.current) {
          window.clearInterval(pollRef.current);
          pollRef.current = null;
        }
      }
    }, 1000);
    return () => {
      if (pollRef.current) {
        window.clearInterval(pollRef.current);
        pollRef.current = null;
      }
    };
  }, [activeJob]);

  const onPickFile = useCallback((f: File | null) => {
    setFile(f);
    setActiveJob(null);
    // allow picking the same file again after removing it
    if (!f && fileInputRef.current) fileInputRef.current.value = "";
  }, []);

  const onDrop = useCallback(
    (e: React.DragEvent<HTMLElement>) => {
      e.preventDefault();
      setDragging(false);
      const f = e.dataTransfer.files?.[0];
      if (f) onPickFile(f);
    },
    [onPickFile],
  );

  const onSubmit = useCallback(async () => {
    if (!file || !target) return;
    setSubmitting(true);
    try {
      const fd = new FormData();
      fd.append("file", file);
      fd.append("target", target);
      const res = await axios.post("models/convert", fd, {
        headers: { "Content-Type": "multipart/form-data" },
      });
      if (res.data?.success) {
        setActiveJob(res.data.job);
        toast.success(t("modelConverter.toast.started"), {
          position: "top-center",
        });
      } else {
        toast.error(res.data?.message ?? t("modelConverter.toast.failed"), {
          position: "top-center",
        });
      }
    } catch (e: unknown) {
      const msg =
        axios.isAxiosError(e) && e.response?.data?.message
          ? e.response.data.message
          : t("modelConverter.toast.failed");
      toast.error(msg, { position: "top-center" });
    } finally {
      setSubmitting(false);
    }
  }, [file, target, t]);

  const downloadUrl =
    activeJob && activeJob.status === "done"
      ? `${axios.defaults.baseURL ?? ""}models/jobs/${activeJob.job_id}/download`
      : null;

  const suggestions = Object.entries(targetsInfo?.detector_suggestions ?? {});
  const running =
    activeJob?.status === "running" || activeJob?.status === "pending";

  return (
    <SettingsPage
      title={t("modelConverter.title")}
      description={
        <>
          {t("modelConverter.desc")}{" "}
          <code className="rounded bg-muted px-1 py-0.5 text-xs">
            /config/model_cache/converted/
          </code>
        </>
      }
    >
      <div className="grid gap-6 md:grid-cols-[1.4fr_1fr]">
        <SettingsGroup title={t("modelConverter.file.title")}>
          <input
            ref={fileInputRef}
            id="model-file"
            type="file"
            className="sr-only"
            accept={ACCEPT}
            onChange={(e) => onPickFile(e.target.files?.[0] ?? null)}
          />
          {file ? (
            <div className="flex items-center gap-3">
              <LuFile className="size-6 shrink-0 text-primary" />
              <div className="min-w-0 flex-1">
                <div className="truncate font-mono text-sm">{file.name}</div>
                <div className="text-xs text-muted-foreground">
                  {(file.size / (1024 * 1024)).toFixed(2)} MB
                </div>
              </div>
              <Button
                size="sm"
                variant="ghost"
                aria-label={t("modelConverter.file.remove")}
                disabled={running}
                onClick={() => onPickFile(null)}
              >
                <LuX className="size-4" />
              </Button>
            </div>
          ) : (
            <button
              type="button"
              onClick={() => fileInputRef.current?.click()}
              onDragOver={(e) => {
                e.preventDefault();
                setDragging(true);
              }}
              onDragLeave={() => setDragging(false)}
              onDrop={onDrop}
              className={cn(
                "flex min-h-36 w-full flex-col items-center justify-center gap-2 rounded-md border-2 border-dashed border-muted-foreground/30 p-4 text-center transition-colors hover:border-primary/60 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring",
                dragging && "border-primary bg-primary/5",
              )}
            >
              <LuUpload className="size-7 text-muted-foreground" />
              <span className="text-sm font-medium">
                {t("modelConverter.file.pick")}
              </span>
              <span className="text-xs text-muted-foreground">
                .pt · .pth · .onnx · .tflite · .h5 · .pb · .engine
              </span>
            </button>
          )}
        </SettingsGroup>

        <SettingsGroup
          title={t("modelConverter.target.title")}
          className="flex flex-col gap-3"
        >
          <Select
            value={target}
            onValueChange={(v) => setTarget(v as TargetFormat)}
          >
            <SelectTrigger aria-label={t("modelConverter.target.title")}>
              <SelectValue
                placeholder={t("modelConverter.target.placeholder")}
              />
            </SelectTrigger>
            <SelectContent>
              {targetsInfo?.targets?.map((tf) => (
                <SelectItem key={tf} value={tf}>
                  {t(`modelConverter.target.formats.${tf}`, {
                    defaultValue: tf,
                  })}
                </SelectItem>
              ))}
            </SelectContent>
          </Select>
          {target && NOTE_TARGETS.includes(target as TargetFormat) && (
            <p className="text-xs text-muted-foreground">
              {t(`modelConverter.target.notes.${target}`)}
            </p>
          )}
          {targetsInfo && (
            <div className="flex flex-wrap items-center gap-1.5 text-xs text-muted-foreground">
              {suggestions.length > 0 ? (
                <>
                  <span>{t("modelConverter.target.suggested")}</span>
                  {/* keyed by detector instance, e.g. "edgetpu:usb" or "cpu#2" */}
                  {suggestions.map(([name, tf]) => (
                    <Badge
                      key={name}
                      variant="outline"
                      className="gap-1 font-mono font-normal"
                    >
                      {name}
                      <span aria-hidden>→</span>
                      <span className="text-foreground">{tf}</span>
                    </Badge>
                  ))}
                </>
              ) : (
                <span>{t("modelConverter.target.noDetectors")}</span>
              )}
            </div>
          )}
          <Button
            variant="select"
            disabled={!file || !target || submitting || running}
            onClick={onSubmit}
          >
            {submitting || running ? (
              <ActivityIndicator className="size-4" />
            ) : (
              t("modelConverter.convert")
            )}
          </Button>
        </SettingsGroup>
      </div>

      {activeJob && (
        <SettingsGroup title={t("modelConverter.job.title")}>
          <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
            <div className="flex items-center gap-2">
              <Badge
                variant="outline"
                className={cn(
                  activeJob.status === "done" &&
                    "border-success/40 text-success",
                  activeJob.status === "error" &&
                    "border-destructive/40 text-destructive",
                  running &&
                    "border-amber-500/40 text-amber-700 dark:text-amber-400",
                )}
              >
                {t(`modelConverter.job.status.${activeJob.status}`)}
              </Badge>
              <span className="font-mono text-xs text-muted-foreground">
                {activeJob.source_format} → {activeJob.target_format}
              </span>
            </div>
            {downloadUrl && (
              <a
                href={downloadUrl}
                download
                className={cn(
                  buttonVariants({ size: "sm", variant: "outline" }),
                  "gap-1.5",
                )}
              >
                <LuDownload className="size-3.5" />
                {t("modelConverter.job.download")}
              </a>
            )}
          </div>
          <Progress
            value={activeJob.progress * 100}
            className="h-2"
            aria-label={t("modelConverter.job.title")}
          />
          {activeJob.message && (
            <p
              className={cn(
                "mt-2 text-xs",
                activeJob.status === "error"
                  ? "text-destructive"
                  : "text-muted-foreground",
              )}
            >
              {activeJob.message}
            </p>
          )}
          {(activeJob.log_lines?.length ?? 0) > 0 && (
            <div className="mt-3 max-h-64 overflow-y-auto rounded-md bg-background p-2 font-mono text-[11px] leading-snug text-muted-foreground">
              {activeJob.log_lines.slice(-50).map((line, i) => (
                <div key={i}>{line}</div>
              ))}
            </div>
          )}
          {activeJob.output_path && activeJob.status === "done" && (
            <p className="mt-2 break-all text-xs text-muted-foreground">
              {t("modelConverter.job.savedTo")}{" "}
              <code className="rounded bg-muted px-1 py-0.5">
                {activeJob.output_path}
              </code>
            </p>
          )}
        </SettingsGroup>
      )}
    </SettingsPage>
  );
}
