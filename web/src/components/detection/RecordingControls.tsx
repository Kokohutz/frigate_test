import { IconType } from "react-icons";
import { TbObjectScan, TbUserScan } from "react-icons/tb";
import { useTranslation } from "react-i18next";
import ActivityIndicator from "@/components/indicators/activity-indicator";
import { RecordingDetection } from "@/hooks/use-recording-detection";
import { cn } from "@/lib/utils";

type RecordingControlsProps = {
  recordingDetection: RecordingDetection;
};

/** What this device can add to a recording, for the bar with the player's controls. */
export default function RecordingControls({
  recordingDetection: {
    detection,
    hasBoxes,
    setHasBoxes,
    isTooFast,
    follow,
    isTooFastToFollow,
  },
}: RecordingControlsProps) {
  const { t } = useTranslation(["views/live"]);
  const { status } = detection;

  if (status === "unavailable") {
    return null;
  }

  const problem = status === "failed" ? t("deviceDetection.failed") : undefined;
  const isLoading = status === "loading";
  const { isAutomatic, setIsAutomatic } = follow;

  let boxesTitle = hasBoxes
    ? t("deviceDetection.recording.hideBoxes")
    : t("deviceDetection.recording.showBoxes");
  let followTitle = isAutomatic
    ? t("deviceDetection.follow.stop")
    : t("deviceDetection.follow.start");

  if (hasBoxes && isTooFast) {
    boxesTitle = t("deviceDetection.recording.tooFast");
  }

  if (isAutomatic && isTooFastToFollow) {
    followTitle = t("deviceDetection.recording.tooFastToFollow");
  } else if (isAutomatic && isTooFast) {
    followTitle = t("deviceDetection.recording.tooFast");
  }

  return (
    <>
      <Switch
        Icon={TbObjectScan}
        title={problem ?? boxesTitle}
        isOn={hasBoxes}
        isLoading={isLoading}
        isWaiting={isTooFast}
        isBroken={problem !== undefined}
        onChange={setHasBoxes}
      />
      <Switch
        Icon={TbUserScan}
        title={problem ?? followTitle}
        isOn={isAutomatic}
        // one of them tells it already
        isLoading={isLoading && !hasBoxes}
        isWaiting={isTooFast || isTooFastToFollow}
        isBroken={problem !== undefined}
        onChange={setIsAutomatic}
      />
    </>
  );
}

type SwitchProps = {
  Icon: IconType;
  title: string;
  isOn: boolean;
  isLoading: boolean;
  /** It goes on as soon as the recording is played slower. */
  isWaiting: boolean;
  isBroken: boolean;
  onChange: (isOn: boolean) => void;
};

function Switch({
  Icon,
  title,
  isOn,
  isLoading,
  isWaiting,
  isBroken,
  onChange,
}: SwitchProps) {
  const isActive = isOn && !isBroken;

  return (
    <button
      type="button"
      // easier to hit than it looks, without taking more room than the others
      className="relative -m-1.5 rounded-md p-1.5 outline-none focus-visible:ring-2 focus-visible:ring-selected disabled:cursor-not-allowed disabled:opacity-50"
      title={title}
      aria-label={title}
      aria-pressed={isActive}
      disabled={isBroken}
      onClick={(event) => {
        event.stopPropagation();
        onChange(!isOn);
      }}
    >
      {isActive && isLoading ? (
        <ActivityIndicator size={20} />
      ) : (
        <Icon className={cn("size-5", isActive && isWaiting && "opacity-50")} />
      )}
      <span
        className={cn(
          "absolute inset-x-1.5 bottom-0 h-0.5 rounded-full transition-[opacity,scale] duration-150 motion-reduce:transition-none",
          isActive ? "opacity-100" : "scale-x-0 opacity-0",
          isWaiting ? "bg-primary/50" : "bg-selected",
        )}
      />
    </button>
  );
}
