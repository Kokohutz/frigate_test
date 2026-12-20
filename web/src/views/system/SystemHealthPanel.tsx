import useSWR from "swr";
import {
  CheckCircle2,
  AlertTriangle,
  XCircle,
  RefreshCw,
  ChevronDown,
  ChevronUp,
} from "lucide-react";
import { Badge } from "@/components/ui/badge";
import { useState } from "react";
import { cn } from "@/lib/utils";
import { useTranslation } from "react-i18next";

type CheckStatus = "pass" | "warn" | "fail";

type CheckResult = {
  status: CheckStatus;
  message: string;
  duration_ms: number;
};

type HealthResponse = {
  overall: "healthy" | "degraded" | "critical";
  timestamp: string;
  checks: Record<string, CheckResult>;
};

// Translatable labels live under health.checks.* in views/system.json;
// service binary names are not translated.
const TRANSLATED_CHECKS = new Set([
  "database",
  "config",
  "storage_recordings",
  "storage_cache",
  "storage_hot",
  "storage_cold",
]);

const CHECK_LABELS: Record<string, string> = {
  rust_storage_daemon: "storage-daemon",
  rust_comms_dispatcher: "comms-dispatcher",
  rust_encrypted_storage: "encrypted-storage",
  rust_tiered_storage: "tiered-storage",
  rust_event_router: "event-router",
};

// Preferred display order
const CHECK_ORDER = [
  "database",
  "config",
  "storage_recordings",
  "storage_cache",
  "storage_hot",
  "storage_cold",
  "rust_storage_daemon",
  "rust_comms_dispatcher",
  "rust_encrypted_storage",
  "rust_tiered_storage",
  "rust_event_router",
];

function StatusIcon({ status }: { status: CheckStatus }) {
  if (status === "pass")
    return <CheckCircle2 className="size-4 shrink-0 text-green-500" />;
  if (status === "warn")
    return <AlertTriangle className="size-4 shrink-0 text-yellow-500" />;
  return <XCircle className="size-4 shrink-0 text-destructive" />;
}

function OverallBadge({
  overall,
  count,
}: {
  overall: HealthResponse["overall"];
  count: number;
}) {
  const { t } = useTranslation(["views/system"]);
  if (overall === "healthy")
    return (
      <Badge
        variant="outline"
        className="border-green-500/40 bg-green-500/10 text-green-600 dark:text-green-400"
      >
        <CheckCircle2 className="mr-1.5 size-3" />
        {t("health.checksPassed", { count })}
      </Badge>
    );
  if (overall === "degraded")
    return (
      <Badge
        variant="outline"
        className="border-yellow-500/40 bg-yellow-500/10 text-yellow-600 dark:text-yellow-400"
      >
        <AlertTriangle className="mr-1.5 size-3" />
        {t("health.degraded")}
      </Badge>
    );
  return (
    <Badge
      variant="outline"
      className="border-destructive/40 bg-destructive/10 text-destructive"
    >
      <XCircle className="mr-1.5 size-3" />
      {t("health.critical")}
    </Badge>
  );
}

export default function SystemHealthPanel() {
  const { t } = useTranslation(["views/system"]);
  const [open, setOpen] = useState<boolean>(false);
  const { data, isLoading, mutate, isValidating } = useSWR<HealthResponse>(
    "health",
    {
      refreshInterval: 30_000,
      revalidateOnFocus: false,
    },
  );

  if (isLoading) {
    return (
      <div className="mb-3 flex items-center gap-2 rounded-lg border border-secondary px-4 py-3 text-sm text-muted-foreground">
        <RefreshCw className="size-4 animate-spin" />
        {t("health.runningChecks")}
      </div>
    );
  }

  const checks =
    data?.checks && typeof data.checks === "object" ? data.checks : null;
  if (!data || !checks) return null;

  const entries = CHECK_ORDER.filter((k) => k in checks).map(
    (k) => [k, checks[k]] as [string, CheckResult],
  );
  // Append any keys not in CHECK_ORDER (future-proofing)
  Object.entries(checks).forEach(([k, v]) => {
    if (!CHECK_ORDER.includes(k)) entries.push([k, v]);
  });

  const failCount = entries.filter(([, c]) => c?.status === "fail").length;
  const warnCount = entries.filter(([, c]) => c?.status === "warn").length;

  return (
    <div className="mb-3 rounded-lg border border-secondary">
      {/* Header row — always visible */}
      <div
        role="button"
        tabIndex={0}
        aria-expanded={open}
        className="flex w-full cursor-pointer items-center justify-between rounded-lg px-4 py-3 text-sm transition-colors hover:bg-secondary/30"
        onClick={() => setOpen((o) => !o)}
        onKeyDown={(e) => {
          // ignore keys bubbling up from the nested refresh button
          if (e.target !== e.currentTarget) return;
          if (e.key === "Enter" || e.key === " ") {
            e.preventDefault();
            setOpen((o) => !o);
          }
        }}
      >
        <div className="flex items-center gap-3">
          <OverallBadge overall={data.overall} count={entries.length} />
          {(failCount > 0 || warnCount > 0) && (
            <span className="text-muted-foreground">
              {failCount > 0 && (
                <span className="font-medium text-destructive">
                  {t("health.failing", { count: failCount })}
                </span>
              )}
              {failCount > 0 && warnCount > 0 && (
                <span className="text-muted-foreground">, </span>
              )}
              {warnCount > 0 && (
                <span className="font-medium text-yellow-500 dark:text-yellow-400">
                  {t("health.warning", { count: warnCount })}
                </span>
              )}
            </span>
          )}
        </div>

        <div className="flex items-center gap-2 text-muted-foreground">
          <button
            type="button"
            title={t("health.refresh")}
            aria-label={t("health.refresh")}
            onClick={(e) => {
              e.stopPropagation();
              mutate();
            }}
            className={cn(
              "rounded p-1 transition-colors hover:bg-secondary",
              isValidating && "pointer-events-none opacity-50",
            )}
          >
            <RefreshCw
              className={cn("size-3.5", isValidating && "animate-spin")}
            />
          </button>
          {open ? (
            <ChevronUp className="size-4" />
          ) : (
            <ChevronDown className="size-4" />
          )}
        </div>
      </div>

      {/* Expanded check rows */}
      {open && (
        <div className="divide-y divide-secondary border-t border-secondary">
          {entries.map(([key, check]) => (
            <div
              key={key}
              className="flex items-start gap-3 px-4 py-2.5 text-sm"
            >
              <StatusIcon status={check?.status} />
              <span className="w-48 shrink-0 font-medium text-primary/90">
                {TRANSLATED_CHECKS.has(key)
                  ? t(`health.checks.${key}`)
                  : (CHECK_LABELS[key] ?? key)}
              </span>
              <span className="grow leading-snug text-muted-foreground">
                {check?.message}
              </span>
              <span className="shrink-0 text-xs tabular-nums text-muted-foreground/60">
                {check?.duration_ms}ms
              </span>
            </div>
          ))}
        </div>
      )}
    </div>
  );
}
