import WebRtcPlayer from "./WebRTCPlayer";
import { CameraConfig } from "@/types/frigateConfig";
import AutoUpdatingCameraImage from "../camera/AutoUpdatingCameraImage";
import ActivityIndicator from "../indicators/activity-indicator";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useResizeObserver } from "@/hooks/resize-observer";
import MSEPlayer from "./MsePlayer";
import JSMpegPlayer from "./JSMpegPlayer";
import { MdCircle } from "react-icons/md";
import { Tooltip, TooltipContent, TooltipTrigger } from "../ui/tooltip";
import { useCameraActivity } from "@/hooks/use-camera-activity";
import {
  LiveHealthSample,
  LivePlayerError,
  LivePlayerMode,
  PlayerStatsType,
  VideoResolutionType,
} from "@/types/live";
import { getIconForLabel } from "@/utils/iconUtil";
import Chip from "../indicators/Chip";
import { cn } from "@/lib/utils";
import SoundBadge from "@/components/audio/SoundBadge";
import UnusualBadge from "@/components/unusual/UnusualBadge";
import { TbExclamationCircle } from "react-icons/tb";
import { TooltipPortal } from "@radix-ui/react-tooltip";
import { baseUrl } from "@/api/baseUrl";
import { PlayerStats } from "./PlayerStats";
import { LuVideoOff } from "react-icons/lu";
import { Trans, useTranslation } from "react-i18next";
import { useCameraFriendlyName } from "@/hooks/use-camera-friendly-name";
import { ImageShadowOverlay } from "../overlay/ImageShadowOverlay";
import { getTranslatedLabel } from "@/utils/i18n";
import { formatList } from "@/utils/stringUtil";
import LiveObjectBoxes from "@/components/detection/LiveObjectBoxes";
import PictureFrame from "@/components/detection/PictureFrame";
import { LiveObjects, useLiveObjects } from "@/hooks/use-device-detection";
import { useTellWatching } from "@/hooks/use-modal";
import { PictureElement } from "@/lib/browser-detection/pictures";
import SmoothLayer from "@/components/smooth-video/SmoothLayer";
import SharpLayer from "@/components/zoom/SharpLayer";

/** One of the ways to show a camera live. */
type Source = { stream: string; mode: LivePlayerMode };

type LivePlayerProps = {
  cameraRef?: (ref: HTMLDivElement | null) => void;
  containerRef?: React.MutableRefObject<HTMLDivElement | null>;
  className?: string;
  cameraConfig: CameraConfig;
  streamName: string;
  preferredLiveMode: LivePlayerMode;
  showStillWithoutActivity?: boolean;
  /** Stays live while nothing moves. The still picture is only there until then. */
  keepLive?: boolean;
  /**
   * Another stream only takes over once it plays, and the one from before goes on until
   * then. That takes more of the connection for a moment.
   */
  keepPlaying?: boolean;
  /** One video at a time is enough for most GPUs. */
  canBeSmooth?: boolean;
  alwaysShowCameraName?: boolean;
  /** Leaves out the chips, as the page around tells the same. */
  hideChips?: boolean;
  useWebGL: boolean;
  windowVisible?: boolean;
  playAudio?: boolean;
  volume?: number;
  playInBackground: boolean;
  iOSCompatFullScreen?: boolean;
  pip?: boolean;
  autoLive?: boolean;
  showStats?: boolean;
  onClick?: () => void;
  setFullResolution?: React.Dispatch<React.SetStateAction<VideoResolutionType>>;
  onError?: (error: LivePlayerError) => void;
  onHealthSample?: (sample: LiveHealthSample) => void;
  streamAuto?: boolean;
  onResetLiveMode?: () => void;
  onLiveAspectChange?: (aspectRatio: number | undefined) => void;
  selectedObject?: number;
  /** Makes the objects that this device finds selectable. */
  onSelectObject?: (id: number | null) => void;
  /**
   * Tells what this device finds, null while it doesn't detect. Without this, the
   * player is a tile among others, whose objects don't need as much detail.
   */
  onLiveObjects?: (objects: LiveObjects | null) => void;
  /** Gets what shows the picture, null while there's none. */
  onPictureChange?: (picture: PictureElement | null) => void;
};

export default function LivePlayer({
  cameraRef = undefined,
  containerRef,
  className,
  cameraConfig,
  streamName,
  preferredLiveMode,
  showStillWithoutActivity = true,
  keepLive = false,
  keepPlaying = false,
  canBeSmooth = true,
  alwaysShowCameraName = false,
  hideChips = false,
  useWebGL = false,
  windowVisible = true,
  playAudio = false,
  volume,
  playInBackground = false,
  iOSCompatFullScreen = false,
  pip,
  autoLive = true,
  showStats = false,
  onClick,
  setFullResolution,
  onError,
  onHealthSample,
  streamAuto = false,
  onResetLiveMode,
  onLiveAspectChange,
  selectedObject,
  onSelectObject,
  onLiveObjects,
  onPictureChange,
}: LivePlayerProps) {
  const { t } = useTranslation(["components/player"]);

  const internalContainerRef = useRef<HTMLDivElement | null>(null);
  const overlayRef = useRef<HTMLDivElement | null>(null);

  const cameraName = useCameraFriendlyName(cameraConfig);

  // player is showing on a dashboard if containerRef is not provided

  const inDashboard = containerRef?.current == null;

  const [overlayDimensions] = useResizeObserver(overlayRef);
  const isCompact =
    overlayDimensions.width > 0 && overlayDimensions.width < 280;

  // stats

  const [stats, setStats] = useState<PlayerStatsType>({
    streamType: "-",
    bandwidth: 0, // in kBps
    totalFrames: 0,
    droppedFrames: undefined,
    decodedFrames: 0,
    droppedFrameRate: 0, // percentage
  });

  const streamLabel = useMemo(
    () =>
      Object.keys(cameraConfig.live.streams).find(
        (label) => cameraConfig.live.streams[label] === streamName,
      ),
    [cameraConfig.live.streams, streamName],
  );

  // camera activity

  const {
    enabled: cameraEnabled,
    activeMotion,
    activeTracking,
    objects,
    offline,
  } = useCameraActivity(cameraConfig);

  const cameraActive = useMemo(
    () =>
      !showStillWithoutActivity ||
      (windowVisible && (keepLive || activeMotion || activeTracking)),
    [
      activeMotion,
      activeTracking,
      keepLive,
      showStillWithoutActivity,
      windowVisible,
    ],
  );

  // camera live state

  const [liveReady, setLiveReady] = useState(false);
  const [liveAspect, setLiveAspect] = useState<number | undefined>();

  const handleFullResolution = useCallback(
    (value: React.SetStateAction<VideoResolutionType>) => {
      setFullResolution?.(value);

      if (typeof value === "function") {
        return;
      }

      setLiveAspect(
        value.width && value.height ? value.width / value.height : undefined,
      );
    },
    [setFullResolution],
  );

  useEffect(() => {
    onLiveAspectChange?.(liveReady ? liveAspect : undefined);
  }, [liveReady, liveAspect, onLiveAspectChange]);

  // The card can be a different shape than the picture (a bucketed tile, or a
  // still whose detect aspect differs from the stream), so overlays that are
  // meant to sit on the image have to be fitted to it rather than to the card.
  const pictureAspect = useMemo(() => {
    if (liveReady && liveAspect) {
      return liveAspect;
    }
    const { width, height } = cameraConfig.detect;
    return width && height ? width / height : 16 / 9;
  }, [liveReady, liveAspect, cameraConfig.detect]);

  const liveReadyRef = useRef(liveReady);
  const cameraActiveRef = useRef(cameraActive);

  useEffect(() => {
    liveReadyRef.current = liveReady;
    cameraActiveRef.current = cameraActive;
  }, [liveReady, cameraActive]);

  useEffect(() => {
    if (!autoLive || !liveReady) {
      return;
    }

    if (!cameraActive) {
      const timer = setTimeout(() => {
        if (liveReadyRef.current && !cameraActiveRef.current) {
          setLiveReady(false);
          onResetLiveMode?.();
        }
      }, 500);

      return () => {
        clearTimeout(timer);
      };
    }
    // live mode won't change
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [autoLive, cameraActive, liveReady]);

  // only the camera was the reason if it couldn't be played before it's back

  const wasOffline = useRef(false);

  useEffect(() => {
    if (wasOffline.current && !offline) {
      onResetLiveMode?.();
    }
    wasOffline.current = offline;
  }, [offline, onResetLiveMode]);

  // camera still state

  const stillReloadInterval = useMemo(() => {
    if (!windowVisible || offline || !showStillWithoutActivity) {
      return -1; // no reason to update the image when the window is not visible
    }

    if (liveReady && !cameraActive) {
      return 300;
    }

    if (liveReady) {
      return 60000;
    }

    if (cameraActive) {
      if (autoLive) {
        return 200;
      } else {
        return 59000;
      }
    }

    return 30000;
  }, [
    autoLive,
    showStillWithoutActivity,
    liveReady,
    offline,
    windowVisible,
    cameraActive,
  ]);

  const [key, setKey] = useState(0);

  // a stream or mode change remounts the player in the same render, and the
  // new player is hidden until it plays. jsmpeg plays the camera, not the
  // stream, so a stream change alone keeps it playing
  const [renderedPlayer, setRenderedPlayer] = useState<Source>({
    stream: streamName,
    mode: preferredLiveMode,
  });
  /** The one from before, as long as it goes on because the new one doesn't play yet. */
  const [formerPlayer, setFormerPlayer] = useState<Source | null>(null);
  const shownPlayer = formerPlayer ?? renderedPlayer;

  if (formerPlayer && !liveReady) {
    setFormerPlayer(null);
  }

  const [switchFrame, setSwitchFrame] = useState<HTMLCanvasElement>();
  const holdLastPicture = useCallback(() => {
    setLiveReady(false);

    // Tiles that show the camera still already cover the gap
    if (!showStillWithoutActivity) {
      const frame = captureVideoFrame(overlayRef.current);
      if (frame) {
        setSwitchFrame(frame);
      }
    }
  }, [showStillWithoutActivity]);
  const modeChanged = renderedPlayer.mode !== preferredLiveMode;
  if (modeChanged || renderedPlayer.stream !== streamName) {
    setRenderedPlayer({ stream: streamName, mode: preferredLiveMode });
    if (
      keepPlaying &&
      liveReady &&
      shownPlayer.mode !== "jsmpeg" &&
      preferredLiveMode !== "jsmpeg"
    ) {
      // it may be the one that still plays
      const isBack =
        shownPlayer.stream === streamName &&
        shownPlayer.mode === preferredLiveMode;
      setFormerPlayer(isBack ? null : shownPlayer);
    } else if (modeChanged || preferredLiveMode !== "jsmpeg") {
      // the old video is still in the DOM until this render commits, so its
      // last frame can cover the gap until the new stream plays
      holdLastPicture();
    }
  }

  useEffect(() => {
    if (showStillWithoutActivity && !autoLive) {
      setLiveReady(false);
    }
  }, [showStillWithoutActivity, autoLive]);

  const playerIsPlaying = useCallback(() => {
    setLiveReady(true);
    setFormerPlayer(null);
    setSwitchFrame(undefined);
  }, []);

  // enabled states

  const [isReEnabling, setIsReEnabling] = useState(false);
  const prevCameraEnabledRef = useRef(cameraEnabled ?? true);

  useEffect(() => {
    if (cameraEnabled == undefined) {
      return;
    }
    if (!prevCameraEnabledRef.current && cameraEnabled) {
      // Camera enabled
      setLiveReady(false);
      setIsReEnabling(true);
      setKey((prevKey) => prevKey + 1);
    } else if (prevCameraEnabledRef.current && !cameraEnabled) {
      // Camera disabled
      setLiveReady(false);
      setKey((prevKey) => prevKey + 1);
    }
    prevCameraEnabledRef.current = cameraEnabled;
  }, [cameraEnabled]);

  useEffect(() => {
    if (liveReady && isReEnabling) {
      setIsReEnabling(false);
    }
  }, [liveReady, isReEnabling]);

  // objects that this device finds in the picture

  const [picture, setPicture] = useState<PictureElement | null>(null);

  useEffect(() => {
    setPicture(
      liveReady
        ? (overlayRef.current?.querySelector<PictureElement>(
            "video:not(.hidden), .jsmpeg canvas",
          ) ?? null)
        : null,
    );
  }, [liveReady, shownPlayer.mode, shownPlayer.stream, key]);

  useTellWatching(windowVisible && picture !== null);

  const isTile = onLiveObjects == undefined;
  const liveObjects = useLiveObjects(
    cameraConfig,
    windowVisible ? picture : null,
    isTile,
  );

  useEffect(() => {
    onLiveObjects?.(liveObjects);
  }, [onLiveObjects, liveObjects]);

  useEffect(() => {
    onPictureChange?.(picture);
  }, [onPictureChange, picture]);

  if (!cameraConfig) {
    return <ActivityIndicator />;
  }

  const renderPlayer = (source: Source) => {
    const { stream, mode } = source;

    if (!autoLive || !stream || !cameraEnabled) {
      return null;
    }

    const isShown = liveReady && source === shownPlayer;
    const common = {
      className: `size-full ${isShown ? "" : "hidden"}`,
      camera: stream,
      playbackEnabled: cameraActive || isShown,
      audioEnabled: playAudio,
      volume,
      pip,
      // the former one isn't worth another try
      ...(source === formerPlayer
        ? { onError: holdLastPicture }
        : {
            getStats: showStats,
            setStats,
            setFullResolution: handleFullResolution,
            onPlaying: playerIsPlaying,
            onError,
            onHealthSample,
          }),
    };

    if (mode == "webrtc") {
      return (
        <WebRtcPlayer
          key={`webrtc_${stream}_${key}`}
          {...common}
          iOSCompatFullScreen={iOSCompatFullScreen}
        />
      );
    }

    if (mode == "mse") {
      return "MediaSource" in window || "ManagedMediaSource" in window ? (
        <MSEPlayer
          key={`mse_${stream}_${key}`}
          {...common}
          playInBackground={playInBackground}
          onWaiting={isShown ? holdLastPicture : undefined}
          soundOf={isShown ? cameraConfig.name : undefined}
        />
      ) : (
        <div className="w-5xl text-center text-sm">
          {t("livePlayerRequiredIOSVersion")}
        </div>
      );
    }

    if (mode == "jsmpeg") {
      return cameraActive || !showStillWithoutActivity || liveReady ? (
        <JSMpegPlayer
          key={"jsmpeg_" + key}
          className="flex justify-center overflow-hidden"
          camera={cameraConfig.name}
          width={cameraConfig.detect.width}
          height={cameraConfig.detect.height}
          playbackEnabled={
            cameraActive || !showStillWithoutActivity || liveReady
          }
          useWebGL={useWebGL}
          setStats={setStats}
          containerRef={containerRef ?? internalContainerRef}
          onPlaying={playerIsPlaying}
        />
      ) : null;
    }

    return <ActivityIndicator className={"w-full [.bg-black_&]:text-white"} />;
  };

  return (
    <div
      ref={(node) => {
        overlayRef.current = node;
        if (cameraRef) {
          cameraRef(node);
        } else {
          internalContainerRef.current = node;
        }
      }}
      data-camera={cameraConfig.name}
      className={cn(
        // the card owns the corner: overflow-hidden clips the stream, the still
        // image, and every overlay to this one radius so they stay concentric
        "relative flex w-full cursor-pointer justify-center overflow-hidden rounded-lg outline md:rounded-2xl",
        activeTracking &&
          ((showStillWithoutActivity && !liveReady) || liveReady)
          ? "shadow-severity_alert outline-[3px] outline-severity_alert"
          : "outline-0 outline-background",
        "transition-all duration-500",
        className,
      )}
      onClick={onClick}
      onAuxClick={(e) => {
        if (e.button === 1) {
          window.open(`${baseUrl}#${cameraConfig.name}`, "_blank")?.focus();
        }
      }}
    >
      {cameraEnabled &&
        ((showStillWithoutActivity && !liveReady) || liveReady) && (
          <PictureFrame className="z-10" aspect={pictureAspect}>
            <ImageShadowOverlay />
            {liveObjects && (
              <LiveObjectBoxes
                className="z-20"
                tracker={liveObjects.tracker}
                isTile={isTile}
                selectedId={selectedObject}
                onSelect={onSelectObject}
              />
            )}
          </PictureFrame>
        )}
      {formerPlayer && renderPlayer(formerPlayer)}
      {renderPlayer(renderedPlayer)}
      {!isTile && (
        <SmoothLayer
          video={
            canBeSmooth && windowVisible && picture instanceof HTMLVideoElement
              ? picture
              : null
          }
          aspect={pictureAspect}
        />
      )}
      {!isTile && <SharpLayer picture={windowVisible ? picture : null} />}
      {switchFrame && !liveReady && (
        <div
          className="absolute inset-0"
          ref={(node) => node?.replaceChildren(switchFrame)}
        />
      )}
      {cameraEnabled &&
        !offline &&
        (!showStillWithoutActivity || isReEnabling) &&
        !liveReady && (
          <div className="absolute inset-0 flex items-center justify-center">
            <ActivityIndicator className={"w-full [.bg-black_&]:text-white"} />
          </div>
        )}

      {!hideChips && (
        // without room for both, the name goes above the rest
        <div className="pointer-events-none absolute inset-x-0 top-2 z-40 flex flex-wrap-reverse items-end gap-x-2 pl-3 pr-2">
          {((showStillWithoutActivity && !liveReady) || liveReady) && (
            <div className="pointer-events-auto flex max-w-[60%] flex-wrap items-start gap-x-1.5">
              {objects.length > 0 && (
                <Tooltip>
                  <div className="flex">
                    <TooltipTrigger asChild>
                      <div className="pb-1 text-sm text-white">
                        <Chip
                          className={`z-0 flex items-start justify-between space-x-1 bg-gray-500 bg-gradient-to-br from-gray-400 to-gray-500`}
                        >
                          {[
                            ...new Set([
                              ...(objects || []).map(({ label }) => label),
                            ]),
                          ]
                            .map((label) => {
                              return getIconForLabel(
                                label,
                                "object",
                                "size-3 text-white",
                              );
                            })
                            .sort()}
                        </Chip>
                      </div>
                    </TooltipTrigger>
                  </div>
                  <TooltipPortal>
                    <TooltipContent>
                      {formatList(
                        [
                          ...new Set(
                            (objects || [])
                              .map(({ label, sub_label }) => {
                                const isManual = label.endsWith("verified");
                                const text = isManual ? sub_label : label;
                                const type = isManual ? "manual" : "object";
                                return getTranslatedLabel(text, type);
                              })
                              .filter(
                                (translated) =>
                                  translated &&
                                  !translated.includes("-verified"),
                              ),
                          ),
                        ].sort(),
                      )}
                    </TooltipContent>
                  </TooltipPortal>
                </Tooltip>
              )}
              <UnusualBadge
                objects={objects.flatMap(({ id, label, unusual }) =>
                  unusual ? [{ ...unusual, id, label }] : [],
                )}
              />
              <SoundBadge camera={cameraConfig.name} isSmall={isCompact} />
            </div>
          )}
          <div className="ml-auto flex min-w-0 max-w-full items-center gap-3">
            {(alwaysShowCameraName ||
              (offline && showStillWithoutActivity) ||
              !cameraEnabled) && (
              <Chip
                className={`z-0 flex min-w-0 items-start justify-between space-x-1 bg-gray-500 bg-gradient-to-br from-gray-400 to-gray-500 text-xs capitalize`}
              >
                <span className="truncate">{cameraName}</span>
              </Chip>
            )}
            {autoLive &&
              !offline &&
              activeMotion &&
              ((showStillWithoutActivity && !liveReady) || liveReady) && (
                <MdCircle className="mr-2 size-2 animate-pulse text-danger shadow-danger drop-shadow-md" />
              )}
          </div>
        </div>
      )}

      <div
        className={cn(
          "absolute inset-0 w-full",
          showStillWithoutActivity &&
            !liveReady &&
            !isReEnabling &&
            cameraEnabled
            ? "visible"
            : "invisible",
        )}
      >
        <AutoUpdatingCameraImage
          className="pointer-events-none size-full"
          cameraClasses="relative size-full flex justify-center"
          camera={cameraConfig.name}
          showFps={false}
          reloadInterval={stillReloadInterval}
          periodicCache
        />
      </div>

      {offline && inDashboard && (
        <>
          <div className="absolute inset-0 bg-black/50" />
          <div className="absolute inset-0 left-1/2 top-1/2 flex -translate-x-1/2 -translate-y-1/2 items-center justify-center">
            <div className="flex flex-col items-center justify-center gap-2 rounded-lg bg-background/50 p-3 text-center">
              <div>{t("streamOffline.title")}</div>
              <TbExclamationCircle className="size-6" />
              {!isCompact && (
                <p className="text-center text-sm">
                  <Trans
                    ns="components/player"
                    values={{
                      cameraName: cameraName,
                    }}
                  >
                    streamOffline.desc
                  </Trans>
                </p>
              )}
            </div>
          </div>
        </>
      )}

      {offline && !showStillWithoutActivity && cameraEnabled && (
        <div className="absolute inset-0 left-1/2 top-1/2 flex h-96 w-96 -translate-x-1/2 -translate-y-1/2">
          <div className="flex flex-col items-center justify-center rounded-lg bg-background/50 p-5">
            <p className="my-5 text-lg">{t("streamOffline.title")}</p>
            <TbExclamationCircle className="mb-3 size-10" />
            {!isCompact && (
              <p className="max-w-96 text-center">
                <Trans
                  ns="components/player"
                  values={{
                    cameraName: cameraName,
                  }}
                >
                  streamOffline.desc
                </Trans>
              </p>
            )}
          </div>
        </div>
      )}

      {!cameraEnabled && (
        <div className="relative flex h-full w-full items-center justify-center border border-secondary-foreground bg-background_alt">
          <div className="flex h-32 flex-col items-center justify-center rounded-lg p-4 md:h-48 md:w-48">
            <LuVideoOff className="mb-2 size-8 md:size-10" />
            <p className="max-w-32 text-center text-sm md:max-w-40 md:text-base">
              {t("cameraOff")}
            </p>
          </div>
        </div>
      )}

      {showStats && (
        <PlayerStats
          stats={stats}
          minimal={cameraRef !== undefined}
          streamLabel={preferredLiveMode === "jsmpeg" ? undefined : streamLabel}
          streamAuto={streamAuto}
          isAtRest={!cameraActive && !liveReady}
        />
      )}
    </div>
  );
}

function captureVideoFrame(
  container: HTMLElement | null,
): HTMLCanvasElement | undefined {
  const video =
    container?.querySelector<HTMLVideoElement>("video:not(.hidden)");
  if (!video || video.readyState < HTMLMediaElement.HAVE_CURRENT_DATA) {
    return undefined;
  }

  const canvas = document.createElement("canvas");
  canvas.width = video.videoWidth;
  canvas.height = video.videoHeight;
  canvas.className = "size-full object-contain";
  canvas.getContext("2d")?.drawImage(video, 0, 0);
  return canvas;
}
