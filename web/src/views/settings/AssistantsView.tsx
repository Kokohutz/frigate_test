import { useCallback, useEffect, useMemo, useState } from "react";
import useSWR, { mutate } from "swr";
import axios from "axios";
import { toast } from "sonner";
import { useTranslation } from "react-i18next";
import { Link } from "react-router-dom";
import {
  LuCalendarClock,
  LuEye,
  LuFilm,
  LuHouse,
  LuPencil,
  LuPlay,
  LuPlus,
  LuShieldCheck,
  LuTrash2,
  LuTriangleAlert,
} from "react-icons/lu";
import BlockedHint from "@/components/messages/BlockedHint";
import ChannelChips from "@/components/messages/ChannelChips";
import Hint from "@/components/messages/Hint";
import SettingsPage, {
  SettingsGroup,
} from "@/components/settings/SettingsPage";
import SettingsRow from "@/components/settings/SettingsRow";
import { Switch } from "@/components/ui/switch";
import { Label } from "@/components/ui/label";
import { Skeleton } from "@/components/ui/skeleton";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Toggle } from "@/components/ui/toggle";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import ActivityIndicator from "@/components/indicators/activity-indicator";
import {
  AssistantClipRule,
  AssistantsConfig,
  AssistantWatch,
  FrigateConfig,
} from "@/types/frigateConfig";
import { useDocDomain } from "@/hooks/use-doc-domain";
import { useRuleText } from "@/hooks/use-rule-text";
import { useTimeText } from "@/hooks/use-time-text";
import { cn } from "@/lib/utils";
import { AUTOMATIC_CLIPS } from "@/types/export";
import type { Channel } from "@/types/messages";
import { getShortUnitSize } from "@/utils/storageUtil";
import { formatList } from "@/utils/stringUtil";

type ActivityEntry = {
  ts: number;
  /** When it came up for the first time, if it's something that lasts. */
  since: number;
  kind: string;
  name: string;
  camera: string | null;
  outcome: "ok" | "skipped" | "error";
  summary: string;
  used_model: boolean;
};

type WatchState = {
  answer: boolean | null;
  reason: string;
  checked_at: number | null;
  calls: number;
  skipped: number;
};

type AssistantsStatus = {
  enabled: boolean;
  running: boolean;
  calls_today: number;
  max_calls: number;
  away_since: number | null;
  next_recap: number | null;
  watches: Record<string, WatchState>;
  activity: ActivityEntry[];
  models: { vision: string | null; text: string | null };
  channels: Record<Channel, boolean>;
  /** Where nothing is sent, as local mode is on. */
  blocked_channels: Channel[];
  /** The size is in bytes. */
  clips: { count: number; size: number };
};

/** Only what changes, so that the file doesn't fill up with default values. */
type AssistantsPatch = Partial<Omit<AssistantsConfig, "auto_clips">> & {
  auto_clips?: Partial<Omit<AssistantsConfig["auto_clips"], "keep_days">> & {
    /** `null` takes it out of the file. */
    keep_days?: number | null;
  };
};

const INTERVALS = [1, 5, 10, 15, 30, 60, 180, 720, 1440];
const CPU_LIMITS = [60, 70, 85, 95];
const CALL_LIMITS = [0, 50, 200, 500, 2000];
const PADDINGS = [0, 5, 10, 30];
/** In GB. */
const ROOMS = [1, 2, 5, 10, 20, 50, 100, 200, 500];
/** In days. */
const AGES = [7, 14, 30, 90, 365];
const ANY_AGE = "any";
const CONFIDENCES = [0.7, 0.8, 0.9, 0.95];
const KIND_ICONS: Record<string, typeof LuEye> = {
  recap: LuCalendarClock,
  away: LuHouse,
  alert: LuShieldCheck,
  watch: LuEye,
  clip: LuFilm,
};

function slugify(text: string, taken: string[]) {
  const base =
    text
      .toLowerCase()
      .replace(/[^a-z0-9]+/g, "_")
      .replace(/^_+|_+$/g, "")
      .slice(0, 34) || "rule";
  let name = base;
  let n = 2;
  while (taken.includes(name)) {
    name = `${base}_${n++}`;
  }
  return name;
}

function errorMessage(e: unknown, fallback: string) {
  return axios.isAxiosError(e) && e.response?.data?.message
    ? String(e.response.data.message)
    : fallback;
}

function Divider() {
  return <div className="my-4 border-t border-border" />;
}

export default function AssistantsView() {
  const { t } = useTranslation(["views/settings"]);
  const { getLocaleDocUrl } = useDocDomain();

  useEffect(() => {
    document.title = t("documentTitle.assistants");
  }, [t]);

  const { data: config } = useSWR<FrigateConfig>("config");
  const cfg = config?.assistants;
  const enabled = cfg?.enabled ?? false;
  const { data: status, error: statusError } = useSWR<AssistantsStatus>(
    enabled ? "assistants/status" : null,
    { refreshInterval: 10000 },
  );

  const [saving, setSaving] = useState<string | null>(null);

  const save = useCallback(
    async (key: string, patch: AssistantsPatch) => {
      setSaving(key);
      try {
        const res = await axios.put("config/set", {
          config_data: { assistants: patch },
          requires_restart: 0,
        });
        if (!res.data?.success) {
          throw new Error(res.data?.message);
        }
        await mutate("config");
        await mutate("assistants/status");
        return true;
      } catch (e) {
        toast.error(errorMessage(e, t("assistants.toast.saveFailed")), {
          position: "top-center",
        });
        return false;
      } finally {
        setSaving(null);
      }
    },
    [t],
  );

  const post = useCallback(
    async (url: string, body: object, done: string) => {
      try {
        await axios.post(url, body);
        toast.success(done, { position: "top-center" });
        setTimeout(() => mutate("assistants/status"), 1500);
      } catch (e) {
        toast.error(errorMessage(e, t("assistants.toast.actionFailed")), {
          position: "top-center",
        });
      }
    },
    [t],
  );

  const cameras = useMemo(
    () =>
      Object.values(config?.cameras ?? {})
        .filter((c) => c.enabled_in_config)
        .map((c) => ({
          name: c.name,
          label:
            c.friendly_name ||
            c.name
              .split("_")
              .map((w) => w.charAt(0).toUpperCase() + w.slice(1))
              .join(" "),
        })),
    [config],
  );
  const labels = useMemo(() => {
    const all = new Set<string>();
    Object.values(config?.cameras ?? {}).forEach((c) =>
      c.objects?.track?.forEach((l) => all.add(l)),
    );
    return [...all].sort();
  }, [config]);

  if (!config || !cfg) {
    return <ActivityIndicator />;
  }

  return (
    <SettingsPage
      title={t("assistants.title")}
      description={t("assistants.desc")}
      docsUrl={getLocaleDocUrl("integrations/assistants")}
    >
      <SettingsGroup>
        <SettingsRow
          id="assistants-toggle"
          label={t("assistants.master.label")}
          desc={t("assistants.master.desc")}
        >
          {saving === "enabled" && <ActivityIndicator className="size-4" />}
          <Switch
            id="assistants-toggle"
            checked={enabled}
            disabled={saving !== null}
            onCheckedChange={(v) => save("enabled", { enabled: v })}
          />
        </SettingsRow>
        {enabled && (
          <StatusSummary
            status={status}
            failed={!!statusError}
            isLocal={
              config.local_mode && Object.keys(config.genai ?? {}).length > 0
            }
          />
        )}
      </SettingsGroup>

      {enabled && (
        <>
          <PowerGroup cfg={cfg} save={save} saving={saving} />
          <ChannelsGroup
            config={config}
            cfg={cfg}
            status={status}
            save={save}
            saving={saving}
          />
          <RecapGroup
            cfg={cfg}
            status={status}
            save={save}
            saving={saving}
            onRun={() =>
              post(
                "assistants/run",
                { kind: "recap" },
                t("assistants.recap.queued"),
              )
            }
            onAway={(away) =>
              post(
                "assistants/away",
                { away },
                away
                  ? t("assistants.away.setAway")
                  : t("assistants.away.setHome"),
              )
            }
          />
          <AlertGroup cfg={cfg} labels={labels} save={save} saving={saving} />
          <WatchesGroup
            cfg={cfg}
            status={status}
            cameras={cameras}
            save={save}
            saving={saving}
            onCheck={(name) =>
              post(
                "assistants/run",
                { kind: "watch", name },
                t("assistants.watches.checkQueued"),
              )
            }
          />
          <ClipsGroup
            cfg={cfg}
            status={status}
            cameras={cameras}
            labels={labels}
            save={save}
            saving={saving}
          />
          <ActivityGroup status={status} />
        </>
      )}
    </SettingsPage>
  );
}

type GroupProps = {
  cfg: AssistantsConfig;
  save: (key: string, patch: AssistantsPatch) => Promise<boolean>;
  saving: string | null;
};

function StatusSummary({
  status,
  failed,
  isLocal,
}: {
  status?: AssistantsStatus;
  failed: boolean;
  /** Whether local mode can be the reason why there's no AI model. */
  isLocal: boolean;
}) {
  const { t } = useTranslation(["views/settings"]);

  if (failed) {
    return (
      <p className="mt-4 border-t border-border pt-4 text-sm text-destructive">
        {t("assistants.status.unreachable")}
      </p>
    );
  }
  if (!status) {
    return <Skeleton className="mt-4 h-10 bg-muted-foreground/15" />;
  }

  const noModel = !status.models.vision && !status.models.text;
  const isBlocked = isLocal && noModel;

  return (
    <div className="mt-4 space-y-3 border-t border-border pt-4 text-sm">
      <dl className="grid grid-cols-2 gap-x-6 gap-y-3 sm:grid-cols-3">
        <div className="col-span-2 sm:col-span-1">
          <dt className="text-muted-foreground">
            {t("assistants.status.calls")}
          </dt>
          <dd className="font-medium tabular-nums">
            {t("assistants.status.callsValue", {
              used: status.calls_today,
              max: status.max_calls,
            })}
          </dd>
        </div>
        <div className="min-w-0">
          <dt className="text-muted-foreground">
            {t("assistants.status.vision")}
          </dt>
          <dd className="truncate font-medium">
            {status.models.vision ?? t("assistants.status.none")}
          </dd>
        </div>
        <div className="min-w-0">
          <dt className="text-muted-foreground">
            {t("assistants.status.text")}
          </dt>
          <dd className="truncate font-medium">
            {status.models.text ?? t("assistants.status.none")}
          </dd>
        </div>
      </dl>
      {(noModel || !status.models.vision) && (
        <div className="flex items-start gap-2 rounded-md bg-secondary p-3">
          <LuTriangleAlert className="mt-0.5 size-4 shrink-0 text-amber-500" />
          <p className="text-muted-foreground">
            {isBlocked
              ? t("assistants.status.localMode")
              : noModel
                ? t("assistants.status.noModel")
                : t("assistants.status.noVision")}{" "}
            <Link
              to={`/settings?page=${isBlocked ? "localMode" : "integrationGenerativeAi"}`}
              className="text-primary underline underline-offset-2"
            >
              {isBlocked
                ? t("assistants.status.openLocalMode")
                : t("assistants.status.setUpModel")}
            </Link>
          </p>
        </div>
      )}
    </div>
  );
}

function PowerGroup({ cfg, save, saving }: GroupProps) {
  const { t } = useTranslation(["views/settings"]);
  return (
    <SettingsGroup
      title={t("assistants.power.title")}
      description={t("assistants.power.desc")}
    >
      <SettingsRow
        id="assistants-low-power"
        label={t("assistants.power.lowPower")}
        desc={t("assistants.power.lowPowerDesc")}
      >
        <Switch
          id="assistants-low-power"
          checked={cfg.low_power}
          disabled={saving !== null}
          onCheckedChange={(v) => save("low_power", { low_power: v })}
        />
      </SettingsRow>
      {cfg.low_power && (
        <SettingsRow
          stack
          id="assistants-cpu"
          className="mt-4"
          label={t("assistants.power.cpu")}
          desc={t("assistants.power.cpuDesc")}
        >
          <Select
            value={String(cfg.busy_cpu_percent)}
            onValueChange={(v) => save("cpu", { busy_cpu_percent: Number(v) })}
            disabled={saving !== null}
          >
            <SelectTrigger id="assistants-cpu" className="w-28">
              <SelectValue />
            </SelectTrigger>
            <SelectContent>
              {[...new Set([...CPU_LIMITS, cfg.busy_cpu_percent])]
                .sort((a, b) => a - b)
                .map((v) => (
                  <SelectItem key={v} value={String(v)}>
                    {v}%
                  </SelectItem>
                ))}
            </SelectContent>
          </Select>
        </SettingsRow>
      )}
      <SettingsRow
        stack
        id="assistants-limit"
        className="mt-4"
        label={t("assistants.power.limit")}
        desc={t("assistants.power.limitDesc")}
      >
        <Select
          value={String(cfg.max_model_calls_per_day)}
          onValueChange={(v) =>
            save("limit", { max_model_calls_per_day: Number(v) })
          }
          disabled={saving !== null}
        >
          <SelectTrigger
            id="assistants-limit"
            className="w-auto min-w-32 gap-2"
          >
            <SelectValue />
          </SelectTrigger>
          <SelectContent>
            {[...new Set([...CALL_LIMITS, cfg.max_model_calls_per_day])]
              .sort((a, b) => a - b)
              .map((v) => (
                <SelectItem key={v} value={String(v)}>
                  {v === 0
                    ? t("assistants.power.noCalls")
                    : t("assistants.power.perDay", { count: v })}
                </SelectItem>
              ))}
          </SelectContent>
        </Select>
      </SettingsRow>
    </SettingsGroup>
  );
}

function ChannelsGroup({
  config,
  cfg,
  status,
  save,
  saving,
}: GroupProps & {
  config: FrigateConfig;
  status?: AssistantsStatus;
}) {
  const { t } = useTranslation(["views/settings"]);
  const text = useRuleText(config);
  const unready = cfg.channels.filter(
    (channel) => status?.channels[channel] === false,
  );

  return (
    <SettingsGroup
      title={t("assistants.channels.title")}
      description={t("assistants.channels.desc")}
    >
      <ChannelChips
        label={t("assistants.channels.title")}
        chosen={cfg.channels}
        onChange={(channels) => save("channels", { channels })}
        text={text}
        disabled={saving !== null}
      />
      <div className="mt-3 flex flex-col gap-2 text-sm text-muted-foreground">
        <BlockedHint
          channels={cfg.channels.filter((channel) =>
            status?.blocked_channels.includes(channel),
          )}
          text={text}
        />
        {unready.length > 0 && (
          <Hint isWarning>
            {t("assistants.channels.missing", {
              channels: formatList(unready.map(text.channelText)),
            })}
          </Hint>
        )}
        <Link
          className="self-start text-primary underline underline-offset-2"
          to="/settings?page=messages"
        >
          {t("assistants.channels.setUp")}
        </Link>
      </div>
      <Divider />
      <SettingsRow
        id="assistants-ha"
        label={t("assistants.channels.ha")}
        desc={t("assistants.channels.haDesc")}
      >
        <Switch
          id="assistants-ha"
          checked={cfg.home_assistant_discovery}
          disabled={saving !== null}
          onCheckedChange={(v) => save("ha", { home_assistant_discovery: v })}
        />
      </SettingsRow>
    </SettingsGroup>
  );
}

function RecapGroup({
  cfg,
  status,
  save,
  saving,
  onRun,
  onAway,
}: GroupProps & {
  status?: AssistantsStatus;
  onRun: () => void;
  onAway: (away: boolean) => void;
}) {
  const { t } = useTranslation(["views/settings"]);
  const timeText = useTimeText();
  const [time, setTime] = useState(cfg.daily_recap.time);
  useEffect(() => setTime(cfg.daily_recap.time), [cfg.daily_recap.time]);
  const away = status?.away_since ?? null;

  return (
    <SettingsGroup
      title={t("assistants.recap.title")}
      description={t("assistants.recap.desc")}
    >
      <SettingsRow
        id="recap-toggle"
        label={t("assistants.recap.daily")}
        desc={
          cfg.daily_recap.enabled && status?.next_recap
            ? t("assistants.recap.next", {
                time: timeText(status.next_recap, "moment"),
              })
            : t("assistants.recap.dailyDesc")
        }
      >
        <Switch
          id="recap-toggle"
          checked={cfg.daily_recap.enabled}
          disabled={saving !== null}
          onCheckedChange={(v) =>
            save("recap", { daily_recap: { ...cfg.daily_recap, enabled: v } })
          }
        />
      </SettingsRow>
      {cfg.daily_recap.enabled && (
        <SettingsRow
          stack
          id="recap-time"
          className="mt-4"
          label={t("assistants.recap.time")}
        >
          <Input
            id="recap-time"
            type="time"
            className="w-32"
            value={time}
            onChange={(e) => setTime(e.target.value)}
            onBlur={() =>
              time &&
              time !== cfg.daily_recap.time &&
              save("recapTime", { daily_recap: { ...cfg.daily_recap, time } })
            }
          />
        </SettingsRow>
      )}
      <SettingsRow
        id="recap-model"
        className="mt-4"
        label={t("assistants.recap.useModel")}
        desc={t("assistants.recap.useModelDesc")}
      >
        <Switch
          id="recap-model"
          checked={cfg.daily_recap.use_model && cfg.away_summary.use_model}
          disabled={saving !== null}
          onCheckedChange={(v) =>
            save("recapModel", {
              daily_recap: { ...cfg.daily_recap, use_model: v },
              away_summary: { ...cfg.away_summary, use_model: v },
            })
          }
        />
      </SettingsRow>
      <div className="mt-4">
        <Button size="sm" variant="outline" onClick={onRun}>
          <LuPlay className="mr-2 size-3.5" />
          {t("assistants.recap.runNow")}
        </Button>
      </div>

      <Divider />

      <SettingsRow
        id="away-toggle"
        label={t("assistants.away.label")}
        desc={t("assistants.away.desc")}
      >
        <Switch
          id="away-toggle"
          checked={cfg.away_summary.enabled}
          disabled={saving !== null}
          onCheckedChange={(v) =>
            save("away", { away_summary: { ...cfg.away_summary, enabled: v } })
          }
        />
      </SettingsRow>
      {cfg.away_summary.enabled && (
        <div className="mt-4 flex flex-wrap items-center justify-between gap-3 rounded-md bg-secondary p-3">
          <p className="text-sm">
            {away
              ? t("assistants.away.awaySince", {
                  time: timeText(away, "moment"),
                })
              : t("assistants.away.home")}
          </p>
          <Button
            size="sm"
            variant={away ? "select" : "outline"}
            onClick={() => onAway(!away)}
          >
            {away ? t("assistants.away.imBack") : t("assistants.away.imAway")}
          </Button>
        </div>
      )}
    </SettingsGroup>
  );
}

function LabelChips({
  options,
  selected,
  onChange,
  disabled,
  ariaLabel,
}: {
  options: string[];
  selected: string[];
  onChange: (next: string[]) => void;
  disabled?: boolean;
  ariaLabel: string;
}) {
  return (
    <div className="flex flex-wrap gap-2" role="group" aria-label={ariaLabel}>
      {options.map((label) => {
        const on = selected.includes(label);
        return (
          <Toggle
            key={label}
            size="sm"
            variant="outline"
            pressed={on}
            disabled={disabled}
            className="capitalize data-[state=on]:border-selected data-[state=on]:bg-selected/15 data-[state=on]:text-primary"
            onPressedChange={(p) =>
              onChange(
                p ? [...selected, label] : selected.filter((l) => l !== label),
              )
            }
          >
            {label.replaceAll("_", " ")}
          </Toggle>
        );
      })}
    </div>
  );
}

function AlertGroup({
  cfg,
  labels,
  save,
  saving,
}: GroupProps & { labels: string[] }) {
  const { t } = useTranslation(["views/settings"]);
  const ar = cfg.alert_review;
  const update = (key: string, patch: Partial<typeof ar>) =>
    save(key, { alert_review: { ...ar, ...patch } });

  return (
    <SettingsGroup
      title={t("assistants.alerts.title")}
      description={t("assistants.alerts.desc")}
    >
      <SettingsRow id="alerts-toggle" label={t("assistants.alerts.label")}>
        <Switch
          id="alerts-toggle"
          checked={ar.enabled}
          disabled={saving !== null}
          onCheckedChange={(v) => update("alerts", { enabled: v })}
        />
      </SettingsRow>
      {ar.enabled && (
        <div className="mt-4 space-y-4">
          <div className="space-y-2">
            <p className="text-sm font-medium">
              {t("assistants.alerts.labels")}
            </p>
            <p className="text-sm text-muted-foreground">
              {ar.labels.length
                ? t("assistants.alerts.labelsSome")
                : t("assistants.alerts.labelsAll")}
            </p>
            <LabelChips
              ariaLabel={t("assistants.alerts.labels")}
              options={[...new Set([...labels, ...ar.labels])]}
              selected={ar.labels}
              disabled={saving !== null}
              onChange={(next) => update("alertLabels", { labels: next })}
            />
          </div>
          <SettingsRow
            id="alerts-notify"
            label={t("assistants.alerts.notifyReal")}
            desc={t("assistants.alerts.notifyRealDesc")}
          >
            <Switch
              id="alerts-notify"
              checked={ar.notify_real}
              disabled={saving !== null}
              onCheckedChange={(v) => update("alertNotify", { notify_real: v })}
            />
          </SettingsRow>
          <SettingsRow
            id="alerts-mark"
            label={t("assistants.alerts.autoMark")}
            desc={t("assistants.alerts.autoMarkDesc")}
          >
            <Switch
              id="alerts-mark"
              checked={ar.auto_mark_reviewed}
              disabled={saving !== null}
              onCheckedChange={(v) =>
                update("alertMark", { auto_mark_reviewed: v })
              }
            />
          </SettingsRow>
          {ar.auto_mark_reviewed && (
            <SettingsRow
              stack
              id="alerts-confidence"
              label={t("assistants.alerts.confidence")}
            >
              <Select
                value={String(ar.min_confidence)}
                onValueChange={(v) =>
                  update("alertConfidence", { min_confidence: Number(v) })
                }
                disabled={saving !== null}
              >
                <SelectTrigger id="alerts-confidence" className="w-28">
                  <SelectValue />
                </SelectTrigger>
                <SelectContent>
                  {[...new Set([...CONFIDENCES, ar.min_confidence])]
                    .sort((a, b) => a - b)
                    .map((v) => (
                      <SelectItem key={v} value={String(v)}>
                        {Math.round(v * 100)}%
                      </SelectItem>
                    ))}
                </SelectContent>
              </Select>
            </SettingsRow>
          )}
        </div>
      )}
    </SettingsGroup>
  );
}

type CameraOption = { name: string; label: string };

const EMPTY_WATCH: Omit<AssistantWatch, "name"> = {
  camera: "",
  question: "",
  enabled: true,
  interval_minutes: 15,
  skip_unchanged: true,
  notify: "change",
  active_from: "",
  active_to: "",
};

function WatchForm({
  initial,
  cameras,
  busy,
  onSave,
  onCancel,
}: {
  initial: Omit<AssistantWatch, "name">;
  cameras: CameraOption[];
  busy: boolean;
  onSave: (watch: Omit<AssistantWatch, "name">) => void;
  onCancel: () => void;
}) {
  const { t } = useTranslation(["views/settings"]);
  const [draft, setDraft] = useState(initial);
  const set = (patch: Partial<typeof draft>) =>
    setDraft((d) => ({ ...d, ...patch }));
  const valid = draft.camera && draft.question.trim().length >= 3;
  const hoursValid =
    (!draft.active_from && !draft.active_to) ||
    (!!draft.active_from && !!draft.active_to);

  return (
    <form
      className="space-y-4 rounded-md border border-border p-4"
      onSubmit={(e) => {
        e.preventDefault();
        if (valid && hoursValid) {
          onSave({ ...draft, question: draft.question.trim() });
        }
      }}
    >
      <div className="space-y-1.5">
        <Label htmlFor="watch-question">
          {t("assistants.watches.question")}
        </Label>
        <Input
          id="watch-question"
          value={draft.question}
          maxLength={300}
          placeholder={t("assistants.watches.questionPlaceholder")}
          onChange={(e) => set({ question: e.target.value })}
        />
      </div>
      <div className="grid gap-4 sm:grid-cols-3">
        <div className="space-y-1.5">
          <Label htmlFor="watch-camera">{t("assistants.watches.camera")}</Label>
          <Select
            value={draft.camera}
            onValueChange={(v) => set({ camera: v })}
          >
            <SelectTrigger id="watch-camera">
              <SelectValue placeholder={t("assistants.watches.pickCamera")} />
            </SelectTrigger>
            <SelectContent>
              {cameras.map((c) => (
                <SelectItem key={c.name} value={c.name} className="capitalize">
                  {c.label}
                </SelectItem>
              ))}
            </SelectContent>
          </Select>
        </div>
        <div className="space-y-1.5">
          <Label htmlFor="watch-interval">
            {t("assistants.watches.interval")}
          </Label>
          <Select
            value={String(draft.interval_minutes)}
            onValueChange={(v) => set({ interval_minutes: Number(v) })}
          >
            <SelectTrigger id="watch-interval">
              <SelectValue />
            </SelectTrigger>
            <SelectContent>
              {[...new Set([...INTERVALS, draft.interval_minutes])]
                .sort((a, b) => a - b)
                .map((v) => (
                  <SelectItem key={v} value={String(v)}>
                    {t("assistants.watches.every", { count: v })}
                  </SelectItem>
                ))}
            </SelectContent>
          </Select>
        </div>
        <div className="space-y-1.5">
          <Label htmlFor="watch-notify">{t("assistants.watches.notify")}</Label>
          <Select
            value={draft.notify}
            onValueChange={(v) =>
              set({ notify: v as AssistantWatch["notify"] })
            }
          >
            <SelectTrigger id="watch-notify">
              <SelectValue />
            </SelectTrigger>
            <SelectContent>
              {(["change", "yes", "never"] as const).map((v) => (
                <SelectItem key={v} value={v}>
                  {t(`assistants.watches.notifyOptions.${v}`)}
                </SelectItem>
              ))}
            </SelectContent>
          </Select>
        </div>
      </div>
      <div className="space-y-1.5">
        <p className="text-sm font-medium">{t("assistants.watches.hours")}</p>
        <div className="flex flex-wrap items-center gap-2">
          <Input
            type="time"
            aria-label={t("assistants.watches.from")}
            className="w-32"
            value={draft.active_from}
            onChange={(e) => set({ active_from: e.target.value })}
          />
          <span className="text-sm text-muted-foreground">
            {t("assistants.watches.to")}
          </span>
          <Input
            type="time"
            aria-label={t("assistants.watches.until")}
            className="w-32"
            value={draft.active_to}
            onChange={(e) => set({ active_to: e.target.value })}
          />
        </div>
        <p
          className={cn(
            "text-xs",
            hoursValid ? "text-muted-foreground" : "text-destructive",
          )}
        >
          {hoursValid
            ? t("assistants.watches.hoursHelp")
            : t("assistants.watches.hoursBoth")}
        </p>
      </div>
      <SettingsRow
        id="watch-skip"
        label={t("assistants.watches.skip")}
        desc={t("assistants.watches.skipDesc")}
      >
        <Switch
          id="watch-skip"
          checked={draft.skip_unchanged}
          onCheckedChange={(v) => set({ skip_unchanged: v })}
        />
      </SettingsRow>
      <div className="flex flex-wrap justify-end gap-2">
        <Button type="button" variant="outline" onClick={onCancel}>
          {t("button.cancel", { ns: "common" })}
        </Button>
        <Button
          type="submit"
          variant="select"
          disabled={!valid || !hoursValid || busy}
        >
          {busy && <ActivityIndicator className="mr-2 size-4" />}
          {t("assistants.watches.save")}
        </Button>
      </div>
    </form>
  );
}

function WatchesGroup({
  cfg,
  status,
  cameras,
  save,
  saving,
  onCheck,
}: GroupProps & {
  status?: AssistantsStatus;
  cameras: CameraOption[];
  onCheck: (name: string) => void;
}) {
  const { t } = useTranslation(["views/settings"]);
  const timeText = useTimeText();
  const [editing, setEditing] = useState<string | null>(null);
  const watches = cfg.watches;
  const cameraLabel = (name: string) =>
    cameras.find((c) => c.name === name)?.label ?? name;

  const persist = async (next: AssistantWatch[]) => {
    if (await save("watches", { watches: next })) {
      setEditing(null);
    }
  };

  return (
    <SettingsGroup
      title={t("assistants.watches.title")}
      description={t("assistants.watches.desc")}
    >
      {watches.length === 0 && editing !== "new" && (
        <p className="text-sm text-muted-foreground">
          {t("assistants.watches.empty")}
        </p>
      )}
      <ul className="space-y-3">
        {watches.map((w) => {
          if (editing === w.name) {
            return (
              <li key={w.name}>
                <WatchForm
                  initial={w}
                  cameras={cameras}
                  busy={saving === "watches"}
                  onCancel={() => setEditing(null)}
                  onSave={(draft) =>
                    persist(
                      watches.map((x) =>
                        x.name === w.name ? { ...draft, name: w.name } : x,
                      ),
                    )
                  }
                />
              </li>
            );
          }
          const state = status?.watches?.[w.name];
          return (
            <li
              key={w.name}
              className="flex flex-col gap-3 rounded-md border border-border p-3 sm:flex-row sm:items-start"
            >
              <Switch
                aria-label={t("assistants.watches.enable", {
                  name: w.question,
                })}
                checked={w.enabled}
                disabled={saving !== null}
                className="sm:mt-0.5"
                onCheckedChange={(v) =>
                  persist(
                    watches.map((x) =>
                      x.name === w.name ? { ...x, enabled: v } : x,
                    ),
                  )
                }
              />
              <div className="min-w-0 flex-1 space-y-1">
                <p className="break-words text-sm font-medium">{w.question}</p>
                <p className="text-xs text-muted-foreground">
                  {[
                    cameraLabel(w.camera),
                    t("assistants.watches.every", {
                      count: w.interval_minutes,
                    }),
                    t(`assistants.watches.notifyOptions.${w.notify}`),
                    w.active_from && w.active_to
                      ? `${w.active_from}–${w.active_to}`
                      : null,
                  ]
                    .filter(Boolean)
                    .join(" · ")}
                </p>
                <p className="text-sm">
                  {state?.answer === undefined || state?.answer === null ? (
                    <span className="text-muted-foreground">
                      {t("assistants.watches.notChecked")}
                    </span>
                  ) : (
                    <>
                      <span
                        className={cn(
                          "mr-2 inline-flex rounded px-1.5 py-0.5 text-xs font-medium",
                          state.answer
                            ? "bg-selected/15 text-primary"
                            : "bg-secondary text-secondary-foreground",
                        )}
                      >
                        {state.answer
                          ? t("assistants.watches.yes")
                          : t("assistants.watches.no")}
                      </span>
                      <span className="break-words text-muted-foreground">
                        {state.reason}{" "}
                        {t("assistants.watches.checked", {
                          time: state.checked_at
                            ? timeText(state.checked_at, "moment")
                            : "",
                          count: state.calls,
                          skipped: state.skipped,
                        })}
                      </span>
                    </>
                  )}
                </p>
              </div>
              <div className="flex shrink-0 flex-wrap gap-1">
                <Button
                  size="sm"
                  variant="outline"
                  disabled={!w.enabled}
                  onClick={() => onCheck(w.name)}
                >
                  <LuPlay className="mr-2 size-3.5" />
                  {t("assistants.watches.checkNow")}
                </Button>
                <Button
                  size="sm"
                  variant="ghost"
                  aria-label={t("assistants.watches.edit")}
                  onClick={() => setEditing(w.name)}
                >
                  <LuPencil className="size-4" />
                </Button>
                <Button
                  size="sm"
                  variant="ghost"
                  aria-label={t("assistants.watches.delete")}
                  disabled={saving !== null}
                  onClick={() =>
                    persist(watches.filter((x) => x.name !== w.name))
                  }
                >
                  <LuTrash2 className="size-4 text-destructive" />
                </Button>
              </div>
            </li>
          );
        })}
      </ul>
      {editing === "new" ? (
        <div className={cn(watches.length > 0 && "mt-3")}>
          <WatchForm
            initial={{ ...EMPTY_WATCH, camera: cameras[0]?.name ?? "" }}
            cameras={cameras}
            busy={saving === "watches"}
            onCancel={() => setEditing(null)}
            onSave={(draft) =>
              persist([
                ...watches,
                {
                  ...draft,
                  name: slugify(
                    draft.question,
                    watches.map((x) => x.name),
                  ),
                },
              ])
            }
          />
        </div>
      ) : (
        <Button
          size="sm"
          variant="outline"
          className="mt-3"
          disabled={editing !== null || cameras.length === 0}
          onClick={() => setEditing("new")}
        >
          <LuPlus className="mr-2 size-4" />
          {t("assistants.watches.add")}
        </Button>
      )}
    </SettingsGroup>
  );
}

function ClipsGroup({
  cfg,
  status,
  cameras,
  labels,
  save,
  saving,
}: GroupProps & {
  status?: AssistantsStatus;
  cameras: CameraOption[];
  labels: string[];
}) {
  const { t, i18n } = useTranslation(["views/settings"]);
  const clips = cfg.auto_clips;
  const [adding, setAdding] = useState(false);
  const [camera, setCamera] = useState("all");
  const [picked, setPicked] = useState<string[]>([]);
  const [padding, setPadding] = useState(5);

  const persist = (rules: AssistantClipRule[]) =>
    save("clips", { auto_clips: { rules } });
  const describe = (r: AssistantClipRule) =>
    t("assistants.clips.rule", {
      labels: r.labels.length
        ? r.labels.map((l) => l.replaceAll("_", " ")).join(", ")
        : t("assistants.clips.anyObject"),
      cameras: r.cameras.length
        ? r.cameras
            .map((c) => cameras.find((x) => x.name === c)?.label ?? c)
            .join(", ")
        : t("assistants.clips.allCameras"),
      padding: r.padding_seconds,
    });

  return (
    <SettingsGroup
      title={t("assistants.clips.title")}
      description={t("assistants.clips.desc")}
    >
      <SettingsRow id="clips-toggle" label={t("assistants.clips.label")}>
        <Switch
          id="clips-toggle"
          checked={clips.enabled}
          disabled={saving !== null}
          onCheckedChange={(v) =>
            save("clipsOn", { auto_clips: { enabled: v } })
          }
        />
      </SettingsRow>
      {clips.enabled && (
        <div className="mt-4 space-y-3">
          {clips.rules.length === 0 && !adding && (
            <p className="text-sm text-muted-foreground">
              {t("assistants.clips.empty")}
            </p>
          )}
          <ul className="space-y-2">
            {clips.rules.map((r) => (
              <li
                key={r.name}
                className="flex items-center gap-3 rounded-md border border-border p-3"
              >
                <Switch
                  aria-label={t("assistants.clips.enableRule")}
                  checked={r.enabled}
                  disabled={saving !== null}
                  onCheckedChange={(v) =>
                    persist(
                      clips.rules.map((x) =>
                        x.name === r.name ? { ...x, enabled: v } : x,
                      ),
                    )
                  }
                />
                <p className="min-w-0 flex-1 break-words text-sm first-letter:uppercase">
                  {describe(r)}
                </p>
                <Button
                  size="sm"
                  variant="ghost"
                  aria-label={t("assistants.clips.delete")}
                  disabled={saving !== null}
                  onClick={() =>
                    persist(clips.rules.filter((x) => x.name !== r.name))
                  }
                >
                  <LuTrash2 className="size-4 text-destructive" />
                </Button>
              </li>
            ))}
          </ul>
          {adding ? (
            <form
              className="space-y-4 rounded-md border border-border p-4"
              onSubmit={async (e) => {
                e.preventDefault();
                const name = slugify(
                  `${picked.join("_") || "any"}_${camera}`,
                  clips.rules.map((r) => r.name),
                );
                const ok = await persist([
                  ...clips.rules,
                  {
                    name,
                    cameras: camera === "all" ? [] : [camera],
                    labels: picked,
                    zones: [],
                    padding_seconds: padding,
                    enabled: true,
                  },
                ]);
                if (ok) {
                  setAdding(false);
                  setPicked([]);
                }
              }}
            >
              <div className="space-y-2">
                <p className="text-sm font-medium">
                  {t("assistants.clips.objects")}
                </p>
                <LabelChips
                  ariaLabel={t("assistants.clips.objects")}
                  options={labels}
                  selected={picked}
                  onChange={setPicked}
                />
                <p className="text-xs text-muted-foreground">
                  {t("assistants.clips.objectsHelp")}
                </p>
              </div>
              <div className="grid gap-4 sm:grid-cols-2">
                <div className="space-y-1.5">
                  <Label htmlFor="clip-camera">
                    {t("assistants.watches.camera")}
                  </Label>
                  <Select value={camera} onValueChange={setCamera}>
                    <SelectTrigger id="clip-camera">
                      <SelectValue />
                    </SelectTrigger>
                    <SelectContent>
                      <SelectItem value="all">
                        {t("assistants.clips.allCameras")}
                      </SelectItem>
                      {cameras.map((c) => (
                        <SelectItem key={c.name} value={c.name}>
                          {c.label}
                        </SelectItem>
                      ))}
                    </SelectContent>
                  </Select>
                </div>
                <div className="space-y-1.5">
                  <Label htmlFor="clip-padding">
                    {t("assistants.clips.padding")}
                  </Label>
                  <Select
                    value={String(padding)}
                    onValueChange={(v) => setPadding(Number(v))}
                  >
                    <SelectTrigger id="clip-padding">
                      <SelectValue />
                    </SelectTrigger>
                    <SelectContent>
                      {PADDINGS.map((v) => (
                        <SelectItem key={v} value={String(v)}>
                          {t("assistants.clips.seconds", { count: v })}
                        </SelectItem>
                      ))}
                    </SelectContent>
                  </Select>
                </div>
              </div>
              <div className="flex flex-wrap justify-end gap-2">
                <Button
                  type="button"
                  variant="outline"
                  onClick={() => setAdding(false)}
                >
                  {t("button.cancel", { ns: "common" })}
                </Button>
                <Button
                  type="submit"
                  variant="select"
                  disabled={saving !== null}
                >
                  {t("assistants.clips.save")}
                </Button>
              </div>
            </form>
          ) : (
            <Button size="sm" variant="outline" onClick={() => setAdding(true)}>
              <LuPlus className="mr-2 size-4" />
              {t("assistants.clips.add")}
            </Button>
          )}
        </div>
      )}
      {clips.enabled && (
        <>
          <Divider />
          <SettingsRow
            stack
            id="clips-room"
            label={t("assistants.clips.room")}
            desc={t("assistants.clips.roomHelp")}
          >
            <Select
              value={String(clips.max_gb)}
              onValueChange={(v) =>
                save("clipsRoom", { auto_clips: { max_gb: Number(v) } })
              }
              disabled={saving !== null}
            >
              <SelectTrigger id="clips-room" className="w-60">
                <SelectValue />
              </SelectTrigger>
              <SelectContent>
                {[...new Set([...ROOMS, clips.max_gb])]
                  .sort((a, b) => a - b)
                  .map((v) => (
                    <SelectItem key={v} value={String(v)}>
                      {t("assistants.clips.gb", {
                        size: v.toLocaleString(i18n.language),
                      })}
                    </SelectItem>
                  ))}
              </SelectContent>
            </Select>
          </SettingsRow>
          <SettingsRow
            stack
            id="clips-age"
            className="mt-4"
            label={t("assistants.clips.age")}
            desc={t("assistants.clips.ageHelp")}
          >
            <Select
              value={String(clips.keep_days ?? ANY_AGE)}
              onValueChange={(v) =>
                save("clipsAge", {
                  auto_clips: { keep_days: v === ANY_AGE ? null : Number(v) },
                })
              }
              disabled={saving !== null}
            >
              <SelectTrigger id="clips-age" className="w-60">
                <SelectValue />
              </SelectTrigger>
              <SelectContent>
                <SelectItem value={ANY_AGE}>
                  {t("assistants.clips.anyAge")}
                </SelectItem>
                {[...new Set([...AGES, clips.keep_days])]
                  .filter((v) => v != undefined)
                  .sort((a, b) => a - b)
                  .map((v) => (
                    <SelectItem key={v} value={String(v)}>
                      {v === 365
                        ? t("assistants.clips.year")
                        : t("assistants.clips.days", { count: v })}
                    </SelectItem>
                  ))}
              </SelectContent>
            </Select>
          </SettingsRow>
        </>
      )}
      {status && status.clips.count > 0 && (
        <p className="mt-4 text-sm text-muted-foreground">
          {t("assistants.clips.use", {
            count: status.clips.count,
            size: getShortUnitSize(status.clips.size / 1048576, i18n.language),
          })}{" "}
          {!clips.enabled && t("assistants.clips.useOff")}{" "}
          <Link
            to={`/export?caseId=${AUTOMATIC_CLIPS}`}
            className="whitespace-nowrap text-primary underline underline-offset-2"
          >
            {t("assistants.clips.show")}
          </Link>
        </p>
      )}
    </SettingsGroup>
  );
}

function ActivityGroup({ status }: { status?: AssistantsStatus }) {
  const { t } = useTranslation(["views/settings"]);
  const timeText = useTimeText();
  const entries = status?.activity ?? [];

  return (
    <SettingsGroup
      title={t("assistants.activity.title")}
      description={t("assistants.activity.desc")}
    >
      {!status ? (
        <div className="space-y-2">
          {[0, 1, 2].map((i) => (
            <div
              key={i}
              className="h-10 animate-pulse rounded-md bg-secondary-highlight"
            />
          ))}
        </div>
      ) : entries.length === 0 ? (
        <p className="text-sm text-muted-foreground">
          {t("assistants.activity.empty")}
        </p>
      ) : (
        <ol className="scrollbar-container max-h-96 divide-y divide-border overflow-y-auto">
          {entries.slice(0, 50).map((entry, i) => {
            const Icon = KIND_ICONS[entry.kind] ?? LuPlay;
            return (
              <li
                key={`${entry.ts}-${i}`}
                className="flex gap-3 py-2.5 first:pt-0"
              >
                <Icon
                  className={cn(
                    "mt-0.5 size-4 shrink-0",
                    entry.outcome === "error"
                      ? "text-destructive"
                      : "text-muted-foreground",
                  )}
                  aria-hidden
                />
                <div className="min-w-0 flex-1">
                  <p
                    className={cn(
                      "whitespace-pre-line break-words text-sm",
                      entry.outcome === "skipped" && "text-muted-foreground",
                      entry.outcome === "error" && "text-destructive",
                    )}
                  >
                    {entry.summary}
                  </p>
                  <p className="text-xs text-muted-foreground">
                    {[
                      t(`assistants.activity.kinds.${entry.kind}`, {
                        defaultValue: entry.kind,
                      }),
                      // the others are named in the text above
                      ["watch", "clip"].includes(entry.kind) && entry.name,
                      entry.ts - entry.since < 60
                        ? timeText(entry.ts, "moment")
                        : `${timeText(entry.since, "moment")} – ${timeText(entry.ts, "minute")}`,
                      entry.used_model
                        ? t("assistants.activity.usedModel")
                        : null,
                    ]
                      .filter(Boolean)
                      .join(" · ")}
                  </p>
                </div>
              </li>
            );
          })}
        </ol>
      )}
    </SettingsGroup>
  );
}
