import { ReactNode, useEffect } from "react";
import { useTranslation } from "react-i18next";
import { IconType } from "react-icons";
import {
  LuCamera,
  LuCircle,
  LuExpand,
  LuPictureInPicture2,
  LuSquare,
  LuVolume2,
  LuVolumeX,
} from "react-icons/lu";
import { Link, useNavigate } from "react-router-dom";
import useSWR from "swr";
import { baseUrl } from "@/api/baseUrl";
import { useFrigateReviews } from "@/api/ws";
import DeviceDetectionChip from "@/components/detection/DeviceDetectionChip";
import FollowToggle from "@/components/detection/FollowToggle";
import { SelectedObject } from "@/components/detection/LiveDetectionOverlay";
import TimeAgo from "@/components/dynamic/TimeAgo";
import ActivityIndicator from "@/components/indicators/activity-indicator";
import SwitchWithDescription from "@/components/input/SwitchWithDescription";
import NameButton from "@/components/names/NameButton";
import NameLabel from "@/components/names/NameLabel";
import SmoothToggle from "@/components/smooth-video/SmoothToggle";
import { Button } from "@/components/ui/button";
import { CameraCapture } from "@/hooks/use-camera-capture";
import { useDeviceDetection } from "@/hooks/use-device-detection";
import { useIsAdmin } from "@/hooks/use-is-admin";
import { LiveFollow } from "@/hooks/use-live-follow";
import { linkToPaths } from "@/hooks/use-paths-address";
import { cn } from "@/lib/utils";
import { CameraConfig } from "@/types/frigateConfig";
import { RecordingStartingPoint } from "@/types/record";
import { REVIEW_PADDING, ReviewSegment } from "@/types/review";
import { getTranslatedLabel } from "@/utils/i18n";
import { formatList } from "@/utils/stringUtil";

/** How many of the last things that happened are shown. */
const LATEST = 8;
/** The server needs a moment to save something new. */
const SAVE_TIME = 2000;

type Switchable = { isOn: boolean; toggle: () => void };

type PhoneCameraPanelProps = {
  camera: CameraConfig;
  follow: LiveFollow;
  /** The picture has to stay as it is. */
  isBlocked: boolean;
  /** The camera is turned off. */
  isOff: boolean;
  /** Null if there's none, like with everything else here. */
  sound: Switchable | null;
  pip: Switchable | null;
  onFullscreen: (() => void) | null;
  capture: CameraCapture;
  onHistory: () => void;
  /** What moves the camera and talks through it. */
  children?: ReactNode;
};

/** Everything about a camera below its picture, in words. */
export default function PhoneCameraPanel({
  camera,
  follow,
  isBlocked,
  isOff,
  sound,
  pip,
  onFullscreen,
  capture,
  onHistory,
  children,
}: PhoneCameraPanelProps) {
  const { t } = useTranslation(["views/live", "common"]);

  return (
    <div
      className="scrollbar-container min-h-0 flex-1 overflow-y-auto px-3 pb-6"
      data-testid="phone-camera-panel"
    >
      <div className="flex justify-end pt-3 empty:hidden">
        <SelectedObject
          camera={camera.name}
          follow={follow}
          isBlocked={isBlocked}
        />
      </div>
      <div className="grid grid-cols-[repeat(auto-fit,minmax(4rem,1fr))] gap-1 py-2">
        {sound && (
          <Action
            Icon={sound.isOn ? LuVolume2 : LuVolumeX}
            label={t("phone.sound")}
            isOn={sound.isOn}
            disabled={isOff}
            onClick={sound.toggle}
          />
        )}
        <Action
          Icon={LuCamera}
          label={t("phone.snapshot")}
          isBusy={capture.isSnapshotLoading}
          disabled={isOff}
          onClick={() => void capture.takeSnapshot()}
        />
        <Action
          Icon={capture.isRecording ? LuSquare : LuCircle}
          label={capture.isRecording ? t("phone.stop") : t("phone.record")}
          isOn={capture.isRecording}
          iconClassName={
            capture.isRecording
              ? "fill-current"
              : "fill-destructive text-destructive"
          }
          disabled={isOff}
          onClick={capture.toggleRecording}
        />
        {pip && (
          <Action
            Icon={LuPictureInPicture2}
            label={t("phone.pip")}
            isOn={pip.isOn}
            disabled={isOff}
            onClick={pip.toggle}
          />
        )}
        {onFullscreen && (
          <Action
            Icon={LuExpand}
            label={t("phone.fullscreen")}
            onClick={onFullscreen}
          />
        )}
      </div>
      <div className="pb-4 empty:hidden">{children}</div>
      <section className="flex flex-col gap-4 border-t border-secondary-highlight py-4 text-sm empty:hidden">
        <DetectionRow />
        <FollowToggle
          variant="row"
          camera={camera.name}
          follow={follow}
          disabled={isBlocked}
        />
        <SmoothToggle variant="row" disabled={isOff} />
      </section>
      <LatestEvents camera={camera.name} onHistory={onHistory} />
    </div>
  );
}

type ActionProps = {
  Icon: IconType;
  iconClassName?: string;
  label: string;
  /** Only for what can be turned on and off. */
  isOn?: boolean;
  isBusy?: boolean;
  disabled?: boolean;
  onClick: () => void;
};

function Action({
  Icon,
  iconClassName,
  label,
  isOn,
  isBusy = false,
  disabled = false,
  onClick,
}: ActionProps) {
  return (
    <button
      type="button"
      className="flex min-h-16 flex-col items-center justify-start gap-1.5 rounded-lg px-0.5 pt-1.5 text-center text-xs text-primary-variant outline-none focus-visible:ring-2 focus-visible:ring-selected disabled:opacity-50"
      aria-pressed={isOn}
      disabled={disabled || isBusy}
      onClick={onClick}
    >
      <span
        className={cn(
          "flex size-11 items-center justify-center rounded-full transition-colors duration-150",
          isOn ? "bg-selected text-white" : "bg-secondary text-primary",
        )}
      >
        {isBusy ? (
          <ActivityIndicator size={20} />
        ) : (
          <Icon className={cn("size-5", iconClassName)} />
        )}
      </span>
      {label}
    </button>
  );
}

function DetectionRow() {
  const { t } = useTranslation(["views/live"]);
  const { detection, isOn, setIsOn } = useDeviceDetection();

  if (detection.status === "unavailable") {
    return null;
  }

  return (
    <SwitchWithDescription
      id="phone-device-detection"
      label={t("phone.detect")}
      description={
        <>
          <p>{t("phone.detectDescription")}</p>
          {isOn && (
            <DeviceDetectionChip
              className="-mb-1.5 min-h-8 text-primary-variant"
              variant="statusbar"
            />
          )}
        </>
      }
      checked={isOn}
      onCheckedChange={setIsOn}
    />
  );
}

type LatestEventsProps = { camera: string; onHistory: () => void };

function LatestEvents({ camera, onHistory }: LatestEventsProps) {
  const { t } = useTranslation(["views/live", "common"]);
  const navigate = useNavigate();
  const isAdmin = useIsAdmin();
  const news = useFrigateReviews();
  const { data: reviews, mutate } = useSWR<ReviewSegment[]>([
    "review",
    { cameras: camera, limit: LATEST },
  ]);

  useEffect(() => {
    if (news?.after.camera === camera && news.type !== "update") {
      const timer = window.setTimeout(() => void mutate(), SAVE_TIME);
      return () => window.clearTimeout(timer);
    }
  }, [news, camera, mutate]);

  const open = ({ start_time, severity }: ReviewSegment) =>
    navigate("review", {
      state: {
        severity,
        recording: {
          camera,
          startTime: start_time - REVIEW_PADDING,
          severity,
        } as RecordingStartingPoint,
      },
    });

  return (
    <section className="border-t border-secondary-highlight pt-4">
      <div className="mb-2 flex items-center justify-between gap-2">
        <h2 className="text-sm font-medium text-primary">
          {t("phone.latest")}
        </h2>
        <div className="flex gap-2">
          <Button asChild size="sm">
            <Link to={linkToPaths({ camera })}>
              {t("menu.paths", { ns: "common" })}
            </Link>
          </Button>
          <Button size="sm" onClick={onHistory}>
            {t("button.history", { ns: "common" })}
          </Button>
        </div>
      </div>
      {reviews?.length === 0 && (
        <p className="py-4 text-sm text-muted-foreground">
          {t("phone.nothingYet")}
        </p>
      )}
      <ul className="flex flex-col">
        {reviews?.map((review) => (
          <li key={review.id} className="flex items-center gap-1">
            <button
              type="button"
              className="flex min-w-0 flex-1 items-center gap-3 rounded-lg py-1.5 text-left outline-none focus-visible:ring-2 focus-visible:ring-selected"
              onClick={() => open(review)}
            >
              <img
                className="h-14 w-24 shrink-0 rounded-md bg-secondary object-cover"
                src={`${baseUrl}${review.thumb_path.replace("/media/frigate/", "")}`}
                alt=""
                loading="lazy"
              />
              <span className="flex min-w-0 flex-1 flex-col gap-0.5">
                <span className="flex items-center gap-2">
                  <span className="truncate text-sm text-primary smart-capitalize">
                    {titleOf(review)}
                  </span>
                  {review.severity === "alert" && (
                    <span className="shrink-0 rounded-full bg-severity_alert/20 px-2 py-0.5 text-xs text-primary">
                      {t("phone.alert")}
                    </span>
                  )}
                </span>
                <NameLabel review={review} />
                <TimeAgo
                  className="text-xs text-muted-foreground"
                  time={review.start_time * 1000}
                  dense
                />
              </span>
            </button>
            {isAdmin && strangerOf(review) && (
              <NameButton
                className="h-11 shrink-0"
                id={strangerOf(review)!}
                label="person"
              />
            )}
          </li>
        ))}
      </ul>
    </section>
  );
}

/** Get the only one who was there, if it's a person without a name. */
function strangerOf({ data }: ReviewSegment): string | null {
  const { detections, objects, sub_labels = [] } = data;
  const isAlone =
    detections.length === 1 && objects.every((label) => label === "person");
  return isAlone && objects.length > 0 && sub_labels.length === 0
    ? detections[0]
    : null;
}

function titleOf({ data }: ReviewSegment): string {
  const objects = [...new Set(data.objects)]
    .filter((label) => !label.includes("-verified"))
    .map((label) => getTranslatedLabel(label, "object"));
  const sounds = [...new Set(data.audio)].map((label) =>
    getTranslatedLabel(label, "audio"),
  );
  return formatList([...objects, ...sounds]);
}
