import { useState } from "react";
import { Trans, useTranslation } from "react-i18next";
import { toast } from "sonner";
import AddressForm from "@/components/input/AddressForm";
import ToggleChips from "@/components/input/ToggleChips";
import Hint from "@/components/messages/Hint";
import SettingsRow from "@/components/settings/SettingsRow";
import { Label } from "@/components/ui/label";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import { Switch } from "@/components/ui/switch";
import type { HomeAssistant } from "@/hooks/use-home-assistant";
import {
  getDeviceName,
  getHomeAssistantLink,
  withOwn,
} from "@/lib/homeAssistant";
import type { CameraConfig } from "@/types/frigateConfig";
import type { HomeAssistantConfig } from "@/types/homeAssistant";
import OutsideLink from "./OutsideLink";
import { useSecondsText } from "./use-seconds-text";

const INTERVALS = [10, 30, 60, 300, 900, 3600];
const NEVER = "never";

type ShownProps = {
  home: HomeAssistant;
  settings: HomeAssistantConfig;
  cameras: CameraConfig[];
  /** Tells itself if it goes wrong. */
  onSave: (changes: Partial<HomeAssistantConfig>) => Promise<unknown>;
};

/** What Home Assistant gets to see. */
export default function Shown({ home, settings, cameras, onSave }: ShownProps) {
  const { t } = useTranslation(["views/homeAssistant"]);
  const secondsText = useSecondsText();
  const [isBusy, setIsBusy] = useState(false);
  const { config, status } = home;
  const { enabled, pictures, picture_interval: interval } = settings;
  const isConnected = status?.broker.state === "connected";
  const names = cameras.map(({ name }) => name);
  const chosen = settings.cameras.length
    ? names.filter((name) => settings.cameras.includes(name))
    : names;

  const save = (changes: Partial<HomeAssistantConfig>) => {
    setIsBusy(true);
    onSave(changes).finally(() => setIsBusy(false));
  };

  const choose = (chosen: string[]) => {
    if (chosen.length === 0) {
      toast(t("shown.oneCamera"), { position: "top-center" });
      return;
    }

    // new ones should appear, too
    save({ cameras: chosen.length === names.length ? [] : chosen });
  };

  return (
    <div className="flex flex-col gap-5">
      <SettingsRow
        id="home-assistant-enabled"
        label={t("shown.enabled")}
        desc={t("shown.enabledDesc")}
      >
        <Switch
          id="home-assistant-enabled"
          checked={enabled}
          disabled={isBusy}
          onCheckedChange={(enabled) => save({ enabled })}
        />
      </SettingsRow>
      {enabled && (
        <>
          <div className="flex flex-col gap-3" role="status">
            {status && (
              <Hint>
                {isConnected
                  ? t("shown.count", {
                      devices: t("shown.devices", { count: status.devices }),
                      values: t("shown.values", { count: status.entities }),
                    })
                  : t("shown.notConnected")}
              </Hint>
            )}
          </div>
          {isConnected && status.said_hello === null && (
            <div className="flex flex-wrap items-center gap-x-4 gap-y-2 text-sm">
              <p className="min-w-48 flex-1 text-pretty text-muted-foreground">
                <Trans ns="views/homeAssistant" i18nKey="shown.notThere" />
              </p>
              <OutsideLink
                href={getHomeAssistantLink("config_flow_start", {
                  domain: "mqtt",
                })}
              >
                {t("shown.addMqtt")}
              </OutsideLink>
            </div>
          )}
          {cameras.length > 1 && (
            <div className="flex flex-col gap-2">
              <Label asChild>
                <span>{t("shown.cameras")}</span>
              </Label>
              <ToggleChips
                label={t("shown.cameras")}
                options={cameras.map((camera) => ({
                  value: camera.name,
                  text: getDeviceName(camera),
                }))}
                chosen={chosen}
                onChange={choose}
                disabled={isBusy}
              />
            </div>
          )}
          <SettingsRow
            id="home-assistant-pictures"
            label={t("shown.pictures")}
            desc={t("shown.picturesDesc")}
            stack
          >
            <Select
              value={pictures ? String(interval) : NEVER}
              disabled={isBusy}
              onValueChange={(value) =>
                save(
                  value === NEVER
                    ? { pictures: false }
                    : { pictures: true, picture_interval: Number(value) },
                )
              }
            >
              <SelectTrigger id="home-assistant-pictures" className="w-48">
                <SelectValue />
              </SelectTrigger>
              <SelectContent>
                <SelectItem value={NEVER}>{t("shown.noPictures")}</SelectItem>
                {withOwn(INTERVALS, interval).map((seconds) => (
                  <SelectItem key={seconds} value={String(seconds)}>
                    {secondsText(seconds, "every")}
                  </SelectItem>
                ))}
              </SelectContent>
            </Select>
          </SettingsRow>
          <AddressForm
            // somebody else may have changed it
            key={settings.address}
            id="home-assistant-address"
            label={t("shown.address")}
            desc={t("shown.addressDesc")}
            placeholder={
              config?.messages?.address || "https://frigate.example.com"
            }
            address={settings.address}
            onSave={(address) => onSave({ address })}
          />
          <Hint>{t("shown.duplicates")}</Hint>
        </>
      )}
    </div>
  );
}
