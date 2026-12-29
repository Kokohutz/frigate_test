import { useTranslation } from "react-i18next";
import { Md60Fps } from "react-icons/md";
import CameraFeatureToggle from "@/components/dynamic/CameraFeatureToggle";
import SwitchWithDescription from "@/components/input/SwitchWithDescription";
import ActivityIndicator from "@/components/indicators/activity-indicator";
import { useGpuReason } from "@/hooks/use-gpu-reason";
import { useSmoothTrouble, useSmoothVideo } from "@/hooks/use-smooth-video";
import { cn } from "@/lib/utils";

type SmoothToggleProps = {
  /**
   * toolbar: an icon in a row of others
   * overlay: stands on its own on top of a picture
   * player: an icon in the bar of a player
   * row: a switch with an explanation
   */
  variant: "toolbar" | "overlay" | "player" | "row";
  /** There's no video at the moment. */
  disabled?: boolean;
};

/** Lets this device show more pictures per second than the camera sends. */
export default function SmoothToggle({
  variant,
  disabled = false,
}: SmoothToggleProps) {
  const { t } = useTranslation(["views/live"]);
  const { isOffered, isOn, setIsOn, state } = useSmoothVideo();
  const getReason = useGpuReason();
  useSmoothTrouble(state, isOn);

  if (!isOffered) {
    return null;
  }

  const hasFailed = isOn && state.status === "failed";
  const isActive = isOn && !hasFailed;
  const isLoading = isActive && state.status === "loading";
  const toggle = () => setIsOn(!isOn);
  let title = isOn ? t("smoothVideo.stop") : t("smoothVideo.start");

  if (isOn) {
    switch (state.status) {
      case "loading":
        title = t("smoothVideo.loading");
        break;
      case "waiting":
        title = t("smoothVideo.waiting");
        break;
      case "running":
        title = state.isMoving
          ? t("smoothVideo.running", state)
          : t("smoothVideo.still");
        break;
      case "failed":
        title =
          state.failure === "too-slow"
            ? t("smoothVideo.tooSlow")
            : `${getReason({ reason: state.failure, message: state.message })} ${t("smoothVideo.staysAsItIs")}`;
    }
  }

  if (variant === "toolbar") {
    return (
      <CameraFeatureToggle
        className="p-2 md:p-0"
        Icon={Md60Fps}
        isActive={isActive}
        title={title}
        onClick={toggle}
        disabled={disabled}
        loading={isLoading}
      />
    );
  }

  if (variant === "row") {
    return (
      <SwitchWithDescription
        id="smooth-video"
        label={t("smoothVideo.short")}
        description={isOn ? title : t("smoothVideo.description")}
        checked={isActive}
        disabled={disabled}
        onCheckedChange={setIsOn}
      />
    );
  }

  if (variant === "player") {
    return (
      <button
        type="button"
        // easier to hit than it looks, without taking more room than the others
        className="relative -m-1.5 rounded-md p-1.5 outline-none focus-visible:ring-2 focus-visible:ring-selected"
        title={title}
        aria-label={title}
        aria-pressed={isActive}
        onClick={(event) => {
          event.stopPropagation();
          toggle();
        }}
      >
        {isLoading ? (
          <ActivityIndicator size={20} />
        ) : (
          <Md60Fps className="size-5" />
        )}
        <span
          className={cn(
            "absolute inset-x-1.5 bottom-0 h-0.5 rounded-full bg-selected transition-[opacity,scale] duration-150 motion-reduce:transition-none",
            isActive ? "opacity-100" : "scale-x-0 opacity-0",
          )}
        />
      </button>
    );
  }

  return (
    <button
      type="button"
      className={cn(
        "flex h-8 items-center gap-2 rounded-full px-3 text-sm shadow-sm transition-colors disabled:cursor-not-allowed disabled:opacity-50",
        isActive
          ? "bg-selected text-white"
          : "bg-background_alt/90 text-primary-variant enabled:hover:bg-background_alt",
      )}
      title={title}
      aria-label={t("smoothVideo.title")}
      aria-pressed={isActive}
      disabled={disabled}
      onClick={toggle}
    >
      {isLoading ? (
        <ActivityIndicator className="shrink-0" size={16} />
      ) : (
        <Md60Fps className="size-4 shrink-0" />
      )}
      {t("smoothVideo.short")}
    </button>
  );
}
