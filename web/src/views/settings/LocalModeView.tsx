import { useCallback, useEffect, useState } from "react";
import useSWR, { mutate } from "swr";
import axios from "axios";
import { toast } from "sonner";
import { useTranslation } from "react-i18next";
import { LuBan, LuCheck, LuShieldCheck } from "react-icons/lu";
import { Switch } from "@/components/ui/switch";
import { Label } from "@/components/ui/label";
import ActivityIndicator from "@/components/indicators/activity-indicator";
import SettingsPage, {
  SettingsGroup,
} from "@/components/settings/SettingsPage";
import { FrigateConfig } from "@/types/frigateConfig";
import { cn } from "@/lib/utils";

const BLOCKED_FEATURES = [
  "genai",
  "embeddings",
  "faces",
  "lpr",
  "classification",
  "transcription",
  "frigatePlus",
  "kaggle",
] as const;

export default function LocalModeView() {
  const { t } = useTranslation(["views/settings"]);

  useEffect(() => {
    document.title = t("documentTitle.localMode");
  }, [t]);

  const { data: config } = useSWR<FrigateConfig>("config");
  const [saving, setSaving] = useState(false);
  const localMode = config?.local_mode ?? false;

  const toggle = useCallback(
    async (next: boolean) => {
      setSaving(true);
      try {
        const res = await axios.put("config/set", {
          config_data: { local_mode: next },
          requires_restart: 0,
        });
        if (res.data?.success) {
          await mutate("config");
          toast.success(
            next ? t("localMode.toast.enabled") : t("localMode.toast.disabled"),
            { position: "top-center" },
          );
        } else {
          toast.error(res.data?.message ?? t("localMode.toast.error"), {
            position: "top-center",
          });
        }
      } catch (e: unknown) {
        const msg =
          axios.isAxiosError(e) && e.response?.data?.message
            ? e.response.data.message
            : t("localMode.toast.error");
        toast.error(msg, { position: "top-center" });
      } finally {
        setSaving(false);
      }
    },
    [t],
  );

  return (
    <SettingsPage
      title={t("localMode.title")}
      description={t("localMode.desc")}
    >
      <SettingsGroup>
        <div className="flex items-center justify-between gap-4">
          <div className="flex flex-col gap-1">
            <Label
              htmlFor="local-mode-toggle"
              className="cursor-pointer text-sm font-medium"
            >
              {t("localMode.toggle")}
            </Label>
            <p className="text-sm text-muted-foreground">
              {t("localMode.toggleDesc")}
            </p>
          </div>
          <div className="flex shrink-0 items-center gap-2">
            {saving && <ActivityIndicator className="size-4" />}
            <Switch
              id="local-mode-toggle"
              checked={localMode}
              disabled={saving || !config}
              onCheckedChange={toggle}
            />
          </div>
        </div>
        {localMode && (
          <div
            role="status"
            className="mt-4 flex items-start gap-2 border-t border-border pt-4 text-sm text-amber-700 dark:text-amber-400"
          >
            <LuShieldCheck className="mt-0.5 size-4 shrink-0" />
            <span>{t("localMode.active")}</span>
          </div>
        )}
      </SettingsGroup>

      <SettingsGroup
        title={t("localMode.blocked.title")}
        description={
          localMode
            ? t("localMode.blocked.descActive")
            : t("localMode.blocked.descInactive")
        }
      >
        <ul className="grid gap-x-6 gap-y-2.5 text-sm md:grid-cols-2">
          {BLOCKED_FEATURES.map((key) => (
            <li key={key} className="flex items-start gap-2">
              {localMode ? (
                <LuBan
                  className="mt-0.5 size-4 shrink-0 text-amber-600 dark:text-amber-400"
                  aria-label={t("localMode.blocked.blockedLabel")}
                />
              ) : (
                <span
                  className="mt-[7px] size-1.5 shrink-0 rounded-full bg-muted-foreground/50"
                  aria-hidden
                />
              )}
              <span
                className={cn(localMode ? "text-muted-foreground" : undefined)}
              >
                {t(`localMode.blocked.items.${key}`)}
              </span>
            </li>
          ))}
        </ul>
      </SettingsGroup>

      <SettingsGroup title={t("localMode.stillWorks.title")}>
        <div className="flex items-start gap-2 text-sm text-muted-foreground">
          <LuCheck className="mt-0.5 size-4 shrink-0 text-success" />
          <p>{t("localMode.stillWorks.desc")}</p>
        </div>
      </SettingsGroup>
    </SettingsPage>
  );
}
