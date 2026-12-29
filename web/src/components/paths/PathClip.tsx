import { shiftOfRecordings } from "@/lib/paths/shift";
import {
  useEffect,
  useEffectEvent,
  useMemo,
  useReducer,
  useRef,
  useState,
} from "react";
import { useTranslation } from "react-i18next";
import { LuArrowLeft } from "react-icons/lu";
import PictureFrame from "@/components/detection/PictureFrame";
import ActivityIndicator from "@/components/indicators/activity-indicator";
import { DynamicVideoController } from "@/components/player/dynamic/DynamicVideoController";
import DynamicVideoPlayer from "@/components/player/dynamic/DynamicVideoPlayer";
import { Button } from "@/components/ui/button";
import { DetailStreamProvider } from "@/context/detail-stream-context";
import { useCameraPreviews } from "@/hooks/use-camera-previews";
import { useFullscreen } from "@/hooks/use-fullscreen";
import { serverClock } from "@/lib/auto-view/serverClock";
import { Shape } from "@/lib/paths/shape";
import { Way } from "@/lib/paths/way";
import { cn } from "@/lib/utils";
import { CameraConfig } from "@/types/frigateConfig";
import { VideoResolutionType } from "@/types/live";
import WayOverlay from "./WayOverlay";

const HOUR = 3600;

/** How much to show of what was before, in seconds. */
const LEAD = 3;

/** Until then, the recording isn't there yet. */
const RECORDING_DELAY = 25;

/** Without a picture after so many milliseconds, it's the turn of the next one. */
const PATIENCE = 10_000;

export type Clip = {
  way: Way | null;
  /** When it gets interesting, in seconds since 1970. */
  time: number;
  /** When it's the turn of the next one. Without it, the recording goes on. */
  end: number | null;
};

type PathClipProps = {
  camera: CameraConfig;
  clip: Clip;
  shape: Shape | null;
  onEnded: () => void;
  onClose: () => void;
};

/** Plays the recording of somebody, with their way on top of it. */
export default function PathClip({
  camera,
  clip,
  shape,
  onEnded,
  onClose,
}: PathClipProps) {
  const { t } = useTranslation(["views/paths"]);
  const container = useRef<HTMLDivElement | null>(null);
  const controller = useRef<DynamicVideoController | null>(null);
  const { fullscreen, toggleFullscreen, supportsFullScreen } =
    useFullscreen(container);
  const [{ width, height }, setResolution] = useState<VideoResolutionType>({
    width: camera.detect.width,
    height: camera.detect.height,
  });
  const aspect = height > 0 ? width / height : 16 / 9;
  const { way, time, end } = clip;
  const start = time - LEAD;
  const isReady = useIsPast(time + RECORDING_DELAY);

  // the player shows an hour at most

  const [hour, setHour] = useState(() => hourOf(start));
  const [lastStart, setLastStart] = useState(start);

  if (start !== lastStart) {
    setLastStart(start);
    setHour(hourOf(start));
  }

  const timeRange = useMemo(
    () => ({ after: hour, before: hour + HOUR }),
    [hour],
  );
  const previews = useCameraPreviews(timeRange, { camera: camera.name });

  useEffect(() => {
    // if it's in the video that's there already, there won't be another one
    controller.current?.seekToTimestamp(start, true);
  }, [start]);

  // one after the other

  // at first, it's still the video of the last one
  const isPlaying = useRef(false);
  const isPlaylist = end !== null;
  const goOn = useEffectEvent(onEnded);

  useEffect(() => {
    isPlaying.current = false;

    if (!isPlaylist || !isReady) {
      return;
    }

    const timer = window.setTimeout(() => {
      if (!isPlaying.current) {
        goOn();
      }
    }, PATIENCE);
    return () => window.clearTimeout(timer);
  }, [start, isPlaylist, isReady]);

  const onTimestampUpdate = (now: number) => {
    if (end !== null && now >= end) {
      if (isPlaying.current) {
        isPlaying.current = false;
        onEnded();
      }
    } else if (now >= start - 1) {
      isPlaying.current = true;
    }
  };

  return (
    <div
      ref={container}
      className={cn("absolute inset-0", fullscreen && "bg-black")}
    >
      <PictureFrame aspect={aspect}>
        <div
          className={cn(
            "pointer-events-auto absolute inset-0 overflow-hidden bg-black",
            !fullscreen && "rounded-lg md:rounded-2xl",
          )}
        >
          {isReady ? (
            <DetailStreamProvider
              isDetailMode={false}
              currentTime={0}
              camera={camera.name}
            >
              <DynamicVideoPlayer
                className="size-full"
                camera={camera.name}
                timeRange={timeRange}
                cameraPreviews={previews ?? []}
                startTimestamp={start}
                hotKeys
                fullscreen={fullscreen}
                supportsFullscreen={supportsFullScreen}
                toggleFullscreen={toggleFullscreen}
                isScrubbing={false}
                onControllerReady={(ready) => {
                  controller.current = ready;
                }}
                onTimestampUpdate={onTimestampUpdate}
                onClipEnded={() => {
                  if (end === null) {
                    setHour(hour + HOUR);
                  } else {
                    onEnded();
                  }
                }}
                setFullResolution={setResolution}
                containerRef={container}
                transformedOverlay={
                  <WayOverlay
                    way={way}
                    shape={shape}
                    aspect={aspect}
                    controller={controller}
                    delay={shiftOfRecordings(camera) / 1000}
                  />
                }
              />
            </DetailStreamProvider>
          ) : (
            <div className="flex size-full flex-col items-center justify-center gap-3 text-sm text-white">
              <ActivityIndicator />
              {t("clip.notYet")}
            </div>
          )}
          <Button
            className="absolute left-2 top-2 z-20 gap-2 bg-black/60 text-white hover:bg-black/80"
            size="sm"
            onClick={onClose}
          >
            <LuArrowLeft className="size-4" />
            {t("clip.close")}
          </Button>
        </div>
      </PictureFrame>
    </div>
  );
}

/** Previews and recordings start with full hours, whatever the time zone. */
function hourOf(time: number): number {
  return Math.floor(time / HOUR) * HOUR;
}

/** Whether it's later than that by the server's clock, in seconds since 1970. */
function useIsPast(time: number): boolean {
  const [, lookAgain] = useReducer((count: number) => count + 1, 0);

  useEffect(() => {
    const wait = time * 1000 - serverClock.now();

    if (wait > 0) {
      const timer = window.setTimeout(lookAgain, wait);
      return () => window.clearTimeout(timer);
    }
  }, [time]);

  return serverClock.now() / 1000 >= time;
}
