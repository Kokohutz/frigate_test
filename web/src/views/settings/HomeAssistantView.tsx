import { useCallback, useEffect, useMemo } from "react";
import { Trans, useTranslation } from "react-i18next";
import { toast } from "sonner";
import Automations from "@/components/home-assistant/Automations";
import Connection from "@/components/home-assistant/Connection";
import Shown from "@/components/home-assistant/Shown";
import Stays from "@/components/home-assistant/Stays";
import Video from "@/components/home-assistant/Video";
import ActivityIndicator from "@/components/indicators/activity-indicator";
import SettingsPage, {
  SettingsGroup,
} from "@/components/settings/SettingsPage";
import { useDocDomain } from "@/hooks/use-doc-domain";
import { useHomeAssistant } from "@/hooks/use-home-assistant";
import { getDeviceName } from "@/lib/homeAssistant";
import { isReplayCamera } from "@/utils/cameraUtil";
import { getErrorMessage } from "@/utils/errorUtil";

/** Makes the cameras appear in Home Assistant. */
export default function HomeAssistantView() {
  const { t } = useTranslation(["views/homeAssistant"]);
  const { getLocaleDocUrl } = useDocDomain();
  const home = useHomeAssistant();
  const { config, settings, status, error, put, save } = home;

  useEffect(() => {
    document.title = t("documentTitle");
  }, [t]);

  const cameras = useMemo(
    () =>
      Object.values(config?.cameras ?? {})
        .filter(({ name, enabled }) => enabled && !isReplayCamera(name))
        .sort((a, b) => a.ui.order - b.ui.order),
    [config],
  );

  /** Do something, and tell if it doesn't work. */
  const attempt = useCallback(
    async (action: Promise<unknown>) => {
      try {
        await action;
      } catch (error) {
        toast.error(t("saveFailed", { error: getErrorMessage(error) }), {
          position: "top-center",
        });
      }
    },
    [t],
  );

  if (!config || !settings) {
    return <ActivityIndicator />;
  }

  const isOn = config.mqtt.enabled && settings.enabled;

  return (
    <SettingsPage
      title={t("title")}
      description={t("description")}
      docsUrl={getLocaleDocUrl("integrations/home_assistant_devices")}
    >
      {error && !status && (
        <p className="text-sm text-danger">
          {t("loadFailed", { error: getErrorMessage(error) })}
        </p>
      )}
      <SettingsGroup
        title={t("connection.title")}
        description={t("connection.desc")}
      >
        <Connection home={home} />
      </SettingsGroup>
      {config.mqtt.enabled && (
        <SettingsGroup title={t("shown.title")}>
          <Shown
            home={home}
            settings={settings}
            cameras={cameras}
            onSave={(changes) => attempt(save(changes))}
          />
        </SettingsGroup>
      )}
      {isOn && (
        <>
          <SettingsGroup title={t("stays.title")} description={t("stays.desc")}>
            <Stays
              config={config}
              stays={settings.stays}
              example={`${cameras[0] ? getDeviceName(cameras[0]) : "Front Door"} Person stays`}
              onSave={(stays) => attempt(save({ stays }))}
              onUseModal={() => attempt(put({ modal: { unwatched: true } }))}
            />
          </SettingsGroup>
          <SettingsGroup
            title={t("automations.title")}
            description={t("automations.desc")}
          >
            <Automations />
          </SettingsGroup>
          <SettingsGroup
            title={t("video.title")}
            description={
              <Trans ns="views/homeAssistant" i18nKey="video.desc" />
            }
          >
            <Video config={config} cameras={cameras} />
          </SettingsGroup>
        </>
      )}
    </SettingsPage>
  );
}
