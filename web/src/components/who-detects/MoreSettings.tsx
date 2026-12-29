import { type ReactNode, useEffect, useId, useRef, useState } from "react";
import { useTranslation } from "react-i18next";
import { LuChevronRight } from "react-icons/lu";
import { ConfigSectionTemplate } from "@/components/config-form/sections";
import {
  Collapsible,
  CollapsibleContent,
  CollapsibleTrigger,
} from "@/components/ui/collapsible";
import { Switch } from "@/components/ui/switch";
import type { WhoDetectsChange } from "@/hooks/use-who-detects";
import { cn } from "@/lib/utils";
import type { FrigateConfig } from "@/types/frigateConfig";
import type { SettingsPageProps } from "@/views/settings/SingleSectionPage";
import DocLink from "./DocLink";

type MoreSettingsProps = {
  config: FrigateConfig;
  /** What the settings page knows, such as changes that aren't saved yet. */
  page: SettingsPageProps;
  save: (change: WhoDetectsChange) => Promise<boolean>;
};

/** What else there is to choose for those who find the objects. */
export default function MoreSettings({
  config,
  page,
  save,
}: MoreSettingsProps) {
  const { t } = useTranslation([
    "views/whoDetects",
    "views/settings",
    "config/global",
  ]);
  const { browser_detection: devices, smooth_video: smooth } = config;
  const smoothRef = useRef<HTMLLIElement>(null);
  const { target } = page;

  useEffect(() => {
    if (target?.section === "smoothVideo") {
      smoothRef.current?.scrollIntoView({ block: "center" });
    }
  }, [target]);

  const isShown = devices?.enabled ?? false;

  return (
    <section className="flex flex-col gap-1">
      <h3 className="text-base font-semibold">{t("more.title")}</h3>
      <ul className="divide-y divide-secondary">
        <li className="py-4">
          <SwitchRow
            title={t("more.save")}
            description={t("browser_detection.save.description", {
              ns: "config/global",
            })}
            obstacle={!isShown && t("more.saveNeedsDevice")}
            isOn={isShown && (devices?.save ?? false)}
            onChange={(isOn) => save({ browser_detection: { save: isOn } })}
          />
        </li>
        <SecondLook config={config} page={page} />
        <li ref={smoothRef} className="flex flex-col items-start gap-4 py-4">
          <SwitchRow
            title={t("parts.systemSmoothVideo", { ns: "views/settings" })}
            description={t("smooth_video.enabled.description", {
              ns: "config/global",
            })}
            isOn={smooth?.enabled ?? false}
            onChange={(isOn) => save({ smooth_video: { enabled: isOn } })}
          />
          {smooth?.enabled && (
            <SwitchRow
              title={t("smooth_video.by_default.label", {
                ns: "config/global",
              })}
              description={t("smooth_video.by_default.description", {
                ns: "config/global",
              })}
              isOn={smooth.by_default}
              onChange={(isOn) => save({ smooth_video: { by_default: isOn } })}
            />
          )}
          <DocLink path="configuration/smooth_motion" />
        </li>
      </ul>
    </section>
  );
}

type SwitchRowProps = {
  title: string;
  description: string;
  /** Why it can't be changed right now. */
  obstacle?: ReactNode;
  isOn: boolean;
  onChange: (isOn: boolean) => Promise<unknown>;
};

/** A switch that saves itself. */
function SwitchRow({
  title,
  description,
  obstacle,
  isOn,
  onChange,
}: SwitchRowProps) {
  const id = useId();
  // shown at once, and saved after that
  const [wanted, setWanted] = useState<boolean | null>(null);

  const change = async (isOn: boolean) => {
    setWanted(isOn);
    await onChange(isOn);
    setWanted(null);
  };

  return (
    <div className="flex w-full items-start justify-between gap-6">
      <div className="min-w-0 max-w-prose text-pretty text-sm">
        <label htmlFor={id} className="font-medium">
          {title}
        </label>
        <p id={`${id}-about`} className="text-muted-foreground">
          {description}
          {obstacle && <span className="block text-primary">{obstacle}</span>}
        </p>
      </div>
      <Switch
        id={id}
        aria-describedby={`${id}-about`}
        checked={wanted ?? isOn}
        disabled={!!obstacle || wanted !== null}
        onCheckedChange={(isOn) => void change(isOn)}
      />
    </div>
  );
}

function SecondLook({
  config,
  page,
}: Pick<MoreSettingsProps, "config" | "page">) {
  const { t } = useTranslation(["views/whoDetects", "views/settings"]);
  const rowRef = useRef<HTMLLIElement>(null);
  const {
    target,
    setUnsavedChanges,
    onSectionStatusChange,
    pendingDataBySection,
    onPendingDataChange,
    isSavingAll,
    onSectionSavingChange,
  } = page;
  const [isOpen, setIsOpen] = useState(
    () => pendingDataBySection?.second_look !== undefined,
  );
  const settings = config.second_look;

  useEffect(() => {
    if (target?.section === "secondLook") {
      setIsOpen(true);
      rowRef.current?.scrollIntoView({ block: "start" });
    }
  }, [target]);

  const summary = !settings?.enabled
    ? t("state.off")
    : t(settings.kaggle?.enabled ? "more.onWithKaggle" : "more.on", {
        count: settings.days,
      });

  return (
    <li ref={rowRef} className="py-2">
      <Collapsible open={isOpen} onOpenChange={setIsOpen}>
        <CollapsibleTrigger className="flex min-h-11 w-full items-center justify-between gap-6 rounded-md py-2 text-left text-sm outline-none focus-visible:ring-2 focus-visible:ring-selected">
          <span className="min-w-0 max-w-prose">
            <span className="block font-medium">
              {t("parts.systemSecondLook", { ns: "views/settings" })}
            </span>
            <span className="block text-muted-foreground">{summary}</span>
          </span>
          <LuChevronRight
            aria-hidden
            className={cn(
              "mr-3 size-4 shrink-0 text-muted-foreground transition-transform duration-200 motion-reduce:transition-none",
              isOpen && "rotate-90",
            )}
          />
        </CollapsibleTrigger>
        <CollapsibleContent>
          <div className="flex flex-col gap-4 pb-2 pt-1">
            <DocLink path="configuration/browser_detection#second-look" />
            <ConfigSectionTemplate
              sectionKey="second_look"
              level="global"
              showTitle={false}
              showOverrideIndicator={false}
              noStickyButtons
              onSave={() => setUnsavedChanges?.(false)}
              pendingDataBySection={pendingDataBySection}
              onPendingDataChange={onPendingDataChange}
              onStatusChange={(status) =>
                onSectionStatusChange?.("second_look", "global", status)
              }
              isSavingAll={isSavingAll}
              onSavingChange={onSectionSavingChange}
            />
          </div>
        </CollapsibleContent>
      </Collapsible>
    </li>
  );
}
