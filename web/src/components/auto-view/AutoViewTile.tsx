import { memo, useCallback, useEffect, useRef, useState } from "react";
import { useTranslation } from "react-i18next";
import { TransformComponent, TransformWrapper } from "react-zoom-pan-pinch";
import LivePlayer from "@/components/player/LivePlayer";
import { useCameraFriendlyName } from "@/hooks/use-camera-friendly-name";
import { LiveObjects } from "@/hooks/use-device-detection";
import { useFollow } from "@/hooks/use-follow";
import { useGlide } from "@/hooks/use-glide";
import { CameraStream } from "@/hooks/use-group-streams";
import { Happening } from "@/lib/auto-view/happenings";
import { Rect, Size } from "@/lib/auto-view/layout";
import type { PictureElement } from "@/lib/browser-detection/pictures";
import { cn } from "@/lib/utils";
import { CameraConfig } from "@/types/frigateConfig";
import { LivePlayerError } from "@/types/live";
import { getIconForLabel } from "@/utils/iconUtil";
import AutoViewCaption from "./AutoViewCaption";

/** The page itself decides which part of a picture to show. */
const NO_GESTURE = { disabled: true };
const ignore = () => undefined;

type AutoViewTileProps = {
  camera: CameraConfig;
  stream: CameraStream;
  /** Where it is on the screen, and how large that is. */
  place: Rect;
  screen: Size;
  /** Somebody can see the picture. */
  isShown: boolean;
  /** It's larger than the others. */
  isFront: boolean;
  /** Only one camera is in front. */
  isAlone: boolean;
  /** What goes on there, or what has just been over. */
  happenings: Happening[];
  isOver: boolean;
  /** Has a closer look at what moves. */
  isAutoZoom: boolean;
  onSelect: (camera: string) => void;
  onAspectChange: (camera: string, aspect: number) => void;
  onError: (
    camera: string,
    error: LivePlayerError,
    /** It was about the stream with the most detail. */
    isSharper: boolean,
  ) => void;
  onReset: (camera: string) => void;
};

/** The live picture of one camera, which glides to wherever it belongs. */
export default memo(function AutoViewTile({
  camera,
  stream,
  place,
  screen,
  isShown,
  isFront,
  isAlone,
  happenings,
  isOver,
  isAutoZoom,
  onSelect,
  onAspectChange,
  onError,
  onReset,
}: AutoViewTileProps) {
  const { t } = useTranslation(["views/live"]);
  const tile = useRef<HTMLDivElement>(null);
  const [liveObjects, setLiveObjects] = useState<LiveObjects | null>(null);
  const cameraName = useCameraFriendlyName(camera);
  const { wrapperProps } = useFollow({
    liveObjects: isFront ? liveObjects : null,
    target: isAutoZoom ? "all" : null,
    onTakeOver: ignore,
  });
  useGlide(tile, place, screen, isShown);

  // in front, every detail counts. But that stream takes longer to start, and not
  // every device and connection can play it, so the small one goes first
  const isLarge = isFront && isShown;
  const [picture, setPicture] = useState<PictureElement | null>(null);
  const [hasStarted, setHasStarted] = useState(false);

  useEffect(() => {
    if (!isLarge) {
      setHasStarted(false);
    } else if (picture) {
      setHasStarted(true);
    }
  }, [isLarge, picture]);

  const sharper = isLarge && hasStarted ? stream.sharper : null;
  const isSharper = sharper !== null;

  const { name } = camera;
  const handleError = useCallback(
    (error: LivePlayerError) => onError(name, error, isSharper),
    [name, onError, isSharper],
  );
  const handleReset = useCallback(() => onReset(name), [name, onReset]);
  // while there's only a still picture, the last shape is still the best guess
  const handleAspect = useCallback(
    (aspect: number | undefined) => aspect && onAspectChange(name, aspect),
    [name, onAspectChange],
  );

  const isAlert = happenings.some(({ severity }) => severity === "alert");
  const isRunning = happenings.length > 0 && !isOver;

  return (
    <div
      ref={tile}
      role="group"
      aria-label={cameraName}
      className={cn(
        "absolute origin-top-left overflow-hidden rounded-md md:rounded-lg",
        isFront && "z-10",
      )}
      style={place}
    >
      <TransformWrapper
        {...wrapperProps}
        minScale={1}
        panning={NO_GESTURE}
        pinch={NO_GESTURE}
        wheel={NO_GESTURE}
        doubleClick={NO_GESTURE}
      >
        <TransformComponent
          wrapperStyle={{ width: "100%", height: "100%" }}
          contentStyle={{ width: "100%", height: "100%" }}
        >
          <LivePlayer
            className="size-full cursor-[inherit] rounded-none bg-neutral-950 md:rounded-none"
            cameraConfig={camera}
            streamName={(sharper ?? stream).name}
            preferredLiveMode={(sharper ?? stream).mode}
            keepPlaying
            canBeSmooth={isAlone}
            autoLive={isFront || stream.type !== "no-streaming"}
            showStillWithoutActivity={stream.type !== "continuous" || !isShown}
            keepLive={isFront}
            useWebGL={stream.useWebGL}
            windowVisible={isShown}
            playInBackground={false}
            hideChips
            onError={handleError}
            onResetLiveMode={handleReset}
            onLiveAspectChange={handleAspect}
            onLiveObjects={isFront ? setLiveObjects : undefined}
            onPictureChange={setPicture}
          />
        </TransformComponent>
      </TransformWrapper>
      <div
        className={cn(
          "pointer-events-none absolute inset-0 z-20 rounded-[inherit] transition-colors duration-300",
          isFront ? "border-[3px]" : "border-2",
          isRunning
            ? isAlert
              ? "border-severity_alert"
              : "border-severity_detection"
            : "border-transparent",
        )}
      />
      {isFront ? (
        <AutoViewCaption
          camera={camera}
          happenings={happenings}
          isOver={isOver}
          width={place.width}
        />
      ) : (
        <button
          type="button"
          className="absolute inset-0 z-20 flex cursor-[inherit] items-end rounded-[inherit] p-1.5 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-white"
          aria-label={t("autoView.show", { camera: cameraName })}
          onClick={() => onSelect(name)}
        >
          <span
            className={cn(
              "flex min-w-0 max-w-full items-center gap-1.5 rounded bg-black/60 px-1.5 py-0.5 text-white",
              place.width >= 900
                ? "text-lg"
                : place.width >= 480
                  ? "text-sm"
                  : "text-xs",
            )}
          >
            {isRunning &&
              getIconForLabel(
                happenings[0].label,
                happenings[0].kind === "sound" ? "audio" : "object",
                "size-[1em] shrink-0",
              )}
            <span className="truncate smart-capitalize">{cameraName}</span>
          </span>
        </button>
      )}
    </div>
  );
});
