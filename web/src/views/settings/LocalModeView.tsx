import axios from "axios";
import { type ReactNode, useEffect, useId, useState } from "react";
import { useTranslation } from "react-i18next";
import { LuBan, LuCheck, LuServer } from "react-icons/lu";
import { toast } from "sonner";
import useSWR, { useSWRConfig } from "swr";
import ActivityIndicator from "@/components/indicators/activity-indicator";
import ContactList, { ContactRow } from "@/components/local-mode/ContactList";
import SettingsPage, {
  SettingsGroup,
} from "@/components/settings/SettingsPage";
import { Label } from "@/components/ui/label";
import { Skeleton } from "@/components/ui/skeleton";
import { Switch } from "@/components/ui/switch";
import { useDocDomain } from "@/hooks/use-doc-domain";
import { toContacts } from "@/lib/localMode";
import { cn } from "@/lib/utils";
import type { FrigateConfig } from "@/types/frigateConfig";
import type { LocalModeStatus } from "@/types/localMode";
import { getErrorMessage } from "@/utils/errorUtil";

/** A switch that keeps pictures and sound away from the internet. */
export default function LocalModeView() {
  const { t } = useTranslation(["views/settings"]);
  const { getLocaleDocUrl } = useDocDomain();
  const { mutate } = useSWRConfig();
  const { data: config } = useSWR<FrigateConfig>("config");
  const { data: status, error } = useSWR<LocalModeStatus>("local_mode");
  const [isSaving, setIsSaving] = useState(false);
  const isOn = config?.local_mode ?? false;

  useEffect(() => {
    document.title = t("documentTitle.localMode");
  }, [t]);

  const toggle = async (next: boolean) => {
    setIsSaving(true);

    try {
      await axios.put("config/set", {
        config_data: { local_mode: next },
        requires_restart: 0,
      });
      await mutate("config");
      toast.success(next ? t("localMode.toast.on") : t("localMode.toast.off"), {
        position: "top-center",
      });
    } catch (error) {
      toast.error(
        t("localMode.toast.failed", { message: getErrorMessage(error) }),
        { position: "top-center" },
      );
    } finally {
      setIsSaving(false);
    }
  };

  return (
    <SettingsPage
      title={t("localMode.title")}
      description={t("localMode.desc")}
      docsUrl={getLocaleDocUrl("/configuration/local_mode")}
    >
      <SettingsGroup>
        <div className="flex items-center justify-between gap-4">
          <div className="flex flex-col gap-1">
            <Label
              htmlFor="local-mode"
              className="cursor-pointer text-sm font-medium"
            >
              {t("localMode.title")}
            </Label>
            <p className="text-pretty text-sm text-muted-foreground">
              {t("localMode.atOnce")}
            </p>
          </div>
          <div className="flex shrink-0 items-center gap-2">
            {isSaving && <ActivityIndicator className="size-4" />}
            <Switch
              id="local-mode"
              checked={isOn}
              disabled={isSaving || !config}
              onCheckedChange={toggle}
            />
          </div>
        </div>
      </SettingsGroup>

      <SettingsGroup title={t("localMode.meaning")}>
        {config && status ? (
          <Meaning config={config} status={status} isOn={isOn} />
        ) : error ? (
          <p className="text-sm text-muted-foreground">
            {t("localMode.failed")}
          </p>
        ) : (
          <div className="grid grid-cols-1 gap-6 lg:grid-cols-2">
            <Skeleton className="h-32 rounded-lg bg-muted-foreground/15" />
            <Skeleton className="h-32 rounded-lg bg-muted-foreground/15" />
          </div>
        )}
      </SettingsGroup>
    </SettingsPage>
  );
}

type MeaningProps = {
  config: FrigateConfig;
  status: LocalModeStatus;
  isOn: boolean;
};

/** Who's blocked with these settings, and what goes on. */
function Meaning({ config, status: { connections }, isOn }: MeaningProps) {
  const { t } = useTranslation(["views/settings"]);
  const blocked = connections.filter(({ is_blocked }) => is_blocked);
  const others = connections.filter(({ is_blocked }) => !is_blocked);

  return (
    <div className="flex flex-col gap-5 text-sm">
      <div className="grid grid-cols-1 gap-x-8 gap-y-6 lg:grid-cols-2">
        <Group
          icon={
            <LuBan
              className={cn(
                isOn
                  ? "text-amber-600 dark:text-amber-400"
                  : "text-muted-foreground",
              )}
            />
          }
          title={isOn ? t("localMode.blocked") : t("localMode.wouldBeBlocked")}
        >
          {blocked.length > 0 ? (
            <ContactList
              contacts={toContacts(blocked)}
              config={config}
              isBlocked
            />
          ) : (
            <li className="text-pretty text-muted-foreground">
              {t("localMode.nothingBlocked")}
            </li>
          )}
        </Group>
        <Group
          icon={<LuCheck className="text-success" />}
          title={isOn ? t("localMode.goesOn") : t("localMode.wouldGoOn")}
        >
          <ContactRow icon={<LuServer />} title={t("localMode.server.name")}>
            <p>
              {connections.some(({ kind }) => kind === "detector")
                ? t("localMode.server.descWithoutDetection")
                : t("localMode.server.desc")}
            </p>
          </ContactRow>
          <ContactList contacts={toContacts(others)} config={config} />
        </Group>
      </div>
      <p className="text-pretty text-xs text-muted-foreground">
        {t("localMode.downloads")}
      </p>
    </div>
  );
}

type GroupProps = {
  icon: ReactNode;
  title: string;
  children: ReactNode;
};

function Group({ icon, title, children }: GroupProps) {
  const id = useId();

  return (
    <section aria-labelledby={id} className="flex min-w-0 flex-col gap-4">
      <h3 id={id} className="flex items-center gap-2 font-medium">
        <span aria-hidden className="[&>svg]:size-4">
          {icon}
        </span>
        {title}
      </h3>
      <ul className="flex flex-col gap-4">{children}</ul>
    </section>
  );
}
