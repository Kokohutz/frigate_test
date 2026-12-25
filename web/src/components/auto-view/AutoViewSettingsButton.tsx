import { ReactNode, useId } from "react";
import { useTranslation } from "react-i18next";
import { LuExternalLink, LuSettings2 } from "react-icons/lu";
import { Link } from "react-router-dom";
import useSWR from "swr";
import SwitchWithDescription from "@/components/input/SwitchWithDescription";
import { Label } from "@/components/ui/label";
import {
  Popover,
  PopoverContent,
  PopoverTrigger,
} from "@/components/ui/popover";
import { RadioGroup, RadioGroupItem } from "@/components/ui/radio-group";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import { useAllowedCameras } from "@/hooks/use-allowed-cameras";
import { useDeviceDetection } from "@/hooks/use-device-detection";
import { useDocDomain } from "@/hooks/use-doc-domain";
import { AutoViewSettings } from "@/lib/auto-view/settings";
import { FrigateConfig } from "@/types/frigateConfig";
import AutoViewButton from "./AutoViewButton";

type AutoViewSettingsButtonProps = {
  settings: AutoViewSettings;
  onChange: (settings: AutoViewSettings) => void;
  cameraGroup: string;
  onCameraGroupChange: (group: string) => void;
  isOpen: boolean;
  onOpenChange: (isOpen: boolean) => void;
};

/** Opens what somebody can choose for the auto view on this device. */
export default function AutoViewSettingsButton({
  settings,
  onChange,
  cameraGroup,
  onCameraGroupChange,
  isOpen,
  onOpenChange,
}: AutoViewSettingsButtonProps) {
  const { t } = useTranslation(["views/live"]);
  const { data: config } = useSWR<FrigateConfig>("config", {
    revalidateOnFocus: false,
  });
  const { getLocaleDocUrl } = useDocDomain();
  const { detection, isOn, setIsOn } = useDeviceDetection();
  const allowedCameras = useAllowedCameras();
  const groups = Object.entries(config?.camera_groups ?? {})
    .filter(
      ([name, { cameras }]) =>
        // that's how the one with all cameras is called
        name !== "default" &&
        cameras.some((camera) => allowedCameras.includes(camera)),
    )
    .sort(([, a], [, b]) => a.order - b.order)
    .map(([name]) => name);
  const change = (changes: Partial<AutoViewSettings>) =>
    onChange({ ...settings, ...changes });

  return (
    <Popover open={isOpen} onOpenChange={onOpenChange}>
      <PopoverTrigger asChild>
        <AutoViewButton
          icon={LuSettings2}
          label={t("autoView.settings.title")}
        />
      </PopoverTrigger>
      <PopoverContent
        className="dark flex max-h-[--radix-popover-content-available-height] w-80 max-w-[calc(100vw-1rem)] flex-col gap-5 overflow-y-auto text-sm"
        side="top"
        align="end"
        sideOffset={8}
        collisionPadding={8}
        aria-label={t("autoView.settings.title")}
      >
        {groups.length > 0 && (
          <Setting title={t("autoView.settings.cameras")}>
            {(id) => (
              <Select value={cameraGroup} onValueChange={onCameraGroupChange}>
                <SelectTrigger aria-labelledby={id}>
                  <SelectValue />
                </SelectTrigger>
                <SelectContent className="dark">
                  <SelectItem value="default">
                    {t("autoView.settings.allCameras")}
                  </SelectItem>
                  {groups.map((group) => (
                    <SelectItem key={group} value={group}>
                      {group}
                    </SelectItem>
                  ))}
                </SelectContent>
              </Select>
            )}
          </Setting>
        )}
        <Setting title={t("autoView.settings.whenQuiet.title")}>
          {(id) => (
            <Choice
              labelledBy={id}
              value={settings.whenQuiet}
              options={{
                cameras: t("autoView.settings.whenQuiet.cameras"),
                dark: t("autoView.settings.whenQuiet.dark"),
              }}
              onChange={(whenQuiet) => change({ whenQuiet })}
            />
          )}
        </Setting>
        <Setting title={t("autoView.settings.severity.title")}>
          {(id) => (
            <Choice
              labelledBy={id}
              value={settings.isAlertsOnly ? "alerts" : "all"}
              options={{
                all: t("autoView.settings.severity.all"),
                alerts: t("autoView.settings.severity.alerts"),
              }}
              onChange={(value) => change({ isAlertsOnly: value === "alerts" })}
            />
          )}
        </Setting>
        {detection.status !== "unavailable" && (
          <SwitchWithDescription
            id="auto-view-zoom"
            label={t("autoView.settings.zoom.title")}
            description={t("autoView.settings.zoom.description")}
            checked={settings.isAutoZoom && isOn}
            onCheckedChange={(isAutoZoom) => {
              change({ isAutoZoom });

              if (isAutoZoom && !isOn) {
                setIsOn(true);
              }
            }}
          />
        )}
        <SwitchWithDescription
          id="auto-view-sound"
          label={t("autoView.settings.sound.title")}
          description={t("autoView.settings.sound.description")}
          checked={settings.hasSound}
          onCheckedChange={(hasSound) => change({ hasSound })}
        />
        <Link
          className="self-start text-primary-variant underline-offset-4 hover:text-primary hover:underline"
          to={getLocaleDocUrl("usage/auto_view#set-up-a-screen-at-the-wall")}
          target="_blank"
          rel="noopener noreferrer"
        >
          {t("autoView.settings.guide")}
          <LuExternalLink className="ml-2 inline-flex size-3" />
        </Link>
      </PopoverContent>
    </Popover>
  );
}

type SettingProps = { title: string; children: (id: string) => ReactNode };

function Setting({ title, children }: SettingProps) {
  const id = useId();

  return (
    <div className="flex flex-col gap-2.5">
      <h3 id={id} className="font-medium leading-none text-primary">
        {title}
      </h3>
      {children(id)}
    </div>
  );
}

type ChoiceProps<T extends string> = {
  labelledBy: string;
  value: T;
  /** The text of each value. */
  options: Record<T, string>;
  onChange: (value: T) => void;
};

function Choice<T extends string>({
  labelledBy,
  value,
  options,
  onChange,
}: ChoiceProps<T>) {
  const id = useId();

  return (
    <RadioGroup
      aria-labelledby={labelledBy}
      value={value}
      onValueChange={(value) => onChange(value as T)}
    >
      {(Object.entries(options) as [T, string][]).map(([value, text]) => (
        <div key={value} className="flex items-center gap-2.5">
          <RadioGroupItem id={`${id}-${value}`} value={value} />
          <Label
            className="flex-1 cursor-pointer py-1 text-sm font-normal text-primary-variant"
            htmlFor={`${id}-${value}`}
          >
            {text}
          </Label>
        </div>
      ))}
    </RadioGroup>
  );
}
