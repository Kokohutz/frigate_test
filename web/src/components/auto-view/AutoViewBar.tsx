import { ReactNode, useState } from "react";
import { useTranslation } from "react-i18next";
import { LuMaximize, LuMinimize, LuX } from "react-icons/lu";
import { useNavigate } from "react-router-dom";
import { useClockText } from "@/hooks/use-clock-text";
import { useWallClock } from "@/hooks/use-wall-clock";
import { AutoViewSettings } from "@/lib/auto-view/settings";
import { cn } from "@/lib/utils";
import AutoViewButton from "./AutoViewButton";
import AutoViewSettingsButton from "./AutoViewSettingsButton";

type AutoViewBarProps = {
  /** Nobody has used the page for a moment, so the buttons can go. */
  isIdle: boolean;
  settings: AutoViewSettings;
  onSettingsChange: (settings: AutoViewSettings) => void;
  cameraGroup: string;
  onCameraGroupChange: (group: string) => void;
  isFullscreen: boolean;
  /** Not there if the browser can't show a page in full screen. */
  onToggleFullscreen?: () => void;
  /** What to tell on the left. */
  children: ReactNode;
};

/** Tells how things are at the bottom of the auto view, with its few buttons. */
export default function AutoViewBar({
  isIdle,
  settings,
  onSettingsChange,
  cameraGroup,
  onCameraGroupChange,
  isFullscreen,
  onToggleFullscreen,
  children,
}: AutoViewBarProps) {
  const { t } = useTranslation(["views/live", "common"]);
  const navigate = useNavigate();
  const [isOpen, setIsOpen] = useState(false);
  const clock = useClockText(useWallClock(60_000));

  return (
    <div className="flex h-12 shrink-0 items-center gap-3 px-3 text-sm text-neutral-400">
      <div className="relative flex h-full min-w-0 flex-1 items-center gap-3">
        <div className="flex min-w-0 flex-1 items-center gap-3">{children}</div>
        <div
          className={cn(
            "flex h-full items-center transition-[opacity,visibility] duration-300",
            // a narrow screen only has room for them in front of the text
            "max-sm:absolute max-sm:right-0 max-sm:bg-black max-sm:before:absolute max-sm:before:inset-y-0 max-sm:before:right-full max-sm:before:w-10 max-sm:before:bg-gradient-to-l max-sm:before:from-black",
            // a touch only wakes them, and doesn't press one that nobody has seen yet
            isIdle && !isOpen
              ? "invisible opacity-0 has-[:focus-visible]:visible has-[:focus-visible]:opacity-100"
              : "[transition-delay:0s,350ms]",
          )}
          data-testid="auto-view-buttons"
        >
          <AutoViewSettingsButton
            settings={settings}
            onChange={onSettingsChange}
            cameraGroup={cameraGroup}
            onCameraGroupChange={onCameraGroupChange}
            isOpen={isOpen}
            onOpenChange={setIsOpen}
          />
          {onToggleFullscreen && (
            <AutoViewButton
              icon={isFullscreen ? LuMinimize : LuMaximize}
              label={
                isFullscreen
                  ? t("button.exitFullscreen", { ns: "common" })
                  : t("button.fullscreen", { ns: "common" })
              }
              onClick={onToggleFullscreen}
            />
          )}
          <AutoViewButton
            icon={LuX}
            label={t("autoView.close")}
            onClick={() => navigate("/")}
          />
        </div>
      </div>
      <time className="shrink-0 text-base tabular-nums text-neutral-300">
        {clock}
      </time>
    </div>
  );
}
