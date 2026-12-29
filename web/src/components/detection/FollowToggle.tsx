import { useTranslation } from "react-i18next";
import { TbUserScan } from "react-icons/tb";
import { useDetectState } from "@/api/ws";
import CameraFeatureToggle from "@/components/dynamic/CameraFeatureToggle";
import SwitchWithDescription from "@/components/input/SwitchWithDescription";
import ActivityIndicator from "@/components/indicators/activity-indicator";
import { useDeviceDetection } from "@/hooks/use-device-detection";
import { LiveFollow } from "@/hooks/use-live-follow";
import { cn } from "@/lib/utils";

type FollowToggleProps = {
  /**
   * toolbar: an icon in a row of others
   * overlay: stands on its own on top of a picture
   * row: a switch with an explanation
   */
  variant: "toolbar" | "overlay" | "row";
  camera: string;
  follow: LiveFollow;
  /** The picture has to stay as it is. */
  disabled: boolean;
};

/** Lets the view of a camera zoom in on whatever moves there. */
export default function FollowToggle({
  variant,
  camera,
  follow: { isAutomatic, setIsAutomatic },
  disabled,
}: FollowToggleProps) {
  const { t } = useTranslation(["views/live"]);
  const { detection } = useDeviceDetection();
  const { payload: detectState } = useDetectState(camera);

  if (detection.status === "unavailable") {
    return null;
  }

  const isImpossible = detectState !== "ON" || detection.status === "failed";
  const isActive = isAutomatic && !isImpossible;
  const isLoading = isActive && detection.status === "loading";
  const toggle = () => setIsAutomatic(!isActive);
  let title = isActive
    ? t("deviceDetection.follow.stop")
    : t("deviceDetection.follow.start");

  if (detectState !== "ON") {
    title = t("deviceDetection.follow.off");
  } else if (detection.status === "failed") {
    title = t("deviceDetection.short.failed");
  }

  if (variant === "toolbar") {
    return (
      <CameraFeatureToggle
        className="p-2 md:p-0"
        Icon={TbUserScan}
        isActive={isActive}
        title={title}
        onClick={toggle}
        disabled={disabled || isImpossible}
        loading={isLoading}
      />
    );
  }

  if (variant === "row") {
    return (
      <SwitchWithDescription
        id="follow-camera"
        label={t("deviceDetection.follow.title")}
        description={
          isImpossible ? title : t("deviceDetection.follow.description")
        }
        checked={isActive}
        disabled={disabled || isImpossible}
        onCheckedChange={setIsAutomatic}
      />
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
      aria-pressed={isActive}
      disabled={disabled || isImpossible}
      onClick={toggle}
    >
      {isLoading ? (
        <ActivityIndicator className="shrink-0" size={16} />
      ) : (
        <TbUserScan className="size-4 shrink-0" />
      )}
      {t("deviceDetection.follow.title")}
    </button>
  );
}
