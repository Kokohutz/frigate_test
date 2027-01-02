import {
  useAudioLiveTranscription,
  useAudioState,
  useAudioTranscriptionState,
  useAutotrackingState,
  useDetectState,
  useEnabledState,
  usePtzCommand,
  useRecordingsState,
  useSnapshotsState,
} from "@/api/ws";
import SmoothToggle from "@/components/smooth-video/SmoothToggle";
import FollowToggle from "@/components/detection/FollowToggle";
import LiveDetectionOverlay from "@/components/detection/LiveDetectionOverlay";
import ZoomMap from "@/components/zoom/ZoomMap";
import CameraFeatureToggle from "@/components/dynamic/CameraFeatureToggle";
import FilterSwitch from "@/components/filter/FilterSwitch";
import LivePlayer from "@/components/player/LivePlayer";
import StreamTechnologySelect from "@/components/player/StreamTechnologySelect";
import LiveStreamSelect from "@/components/player/LiveStreamSelect";
import { useAutoLiveStream } from "@/hooks/use-auto-live-stream";
import { Button } from "@/components/ui/button";
import { Drawer, DrawerContent, DrawerTrigger } from "@/components/ui/drawer";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import {
  Popover,
  PopoverContent,
  PopoverTrigger,
} from "@/components/ui/popover";
import { useResizeObserver } from "@/hooks/resize-observer";
import { useCameraFriendlyName } from "@/hooks/use-camera-friendly-name";
import useKeyboardListener from "@/hooks/use-keyboard-listener";
import { useLiveFollow } from "@/hooks/use-live-follow";
import { linkToPaths } from "@/hooks/use-paths-address";
import { usePlayerRetries } from "@/hooks/use-player-retries";
import { useWebRTCAvailableForStream } from "@/hooks/use-webrtc-availability";
import { CameraConfig, FrigateConfig } from "@/types/frigateConfig";
import {
  LiveAutoReason,
  LivePlayerError,
  TwoWayTalkError,
  LivePlayerMode,
  LiveStreamMetadata,
  VideoResolutionType,
  WebRTCUnavailableReason,
} from "@/types/live";
import { RecordingStartingPoint } from "@/types/record";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  isDesktop,
  isFirefox,
  isIOS,
  isMobile,
  isMobileOnly,
  isTablet,
  useMobileOrientation,
} from "react-device-detect";
import { FaCog, FaCompress, FaExpand } from "react-icons/fa";
import { GiSpeaker, GiSpeakerOff } from "react-icons/gi";
import {
  TbCameraDown,
  TbDeviceRemote,
  TbRecordMail,
  TbRecordMailOff,
  TbViewfinder,
  TbViewfinderOff,
} from "react-icons/tb";
import { IoIosWarning, IoMdArrowRoundBack } from "react-icons/io";
import {
  LuCheck,
  LuEar,
  LuEarOff,
  LuExternalLink,
  LuHistory,
  LuInfo,
  LuPictureInPicture,
  LuPower,
  LuPowerOff,
  LuRoute,
  LuVideo,
  LuVideoOff,
  LuX,
} from "react-icons/lu";
import {
  MdClosedCaption,
  MdClosedCaptionDisabled,
  MdNoPhotography,
  MdOutlineRestartAlt,
  MdPersonOff,
  MdPersonSearch,
  MdPhotoCamera,
} from "react-icons/md";
import { Link, useNavigate } from "react-router-dom";
import { TransformWrapper, TransformComponent } from "react-zoom-pan-pinch";
import useSWR from "swr";
import { cn } from "@/lib/utils";
import { useSessionPersistence } from "@/hooks/use-session-persistence";

import { useUserPersistence } from "@/hooks/use-user-persistence";
import { Label } from "@/components/ui/label";
import { Switch } from "@/components/ui/switch";
import { toast } from "sonner";
import { Toaster } from "@/components/ui/sonner";
import { useIsAdmin } from "@/hooks/use-is-admin";
import { useTranslation } from "react-i18next";
import { useDocDomain } from "@/hooks/use-doc-domain";
import { detectCameraAudioFeatures } from "@/utils/cameraUtil";
import { isRestreamedStream } from "@/utils/liveTranscode";
import CameraRemote from "@/components/remote/CameraRemote";
import { useRemoteOffer } from "@/hooks/use-remote-offer";
import RemoteOffer from "@/components/remote/RemoteOffer";
import RemoteSetup from "@/components/remote/RemoteSetup";
import { useSay, type SayError } from "@/hooks/use-say";
import { useTalk } from "@/hooks/use-talk";
import ObjectSettingsView from "../settings/ObjectSettingsView";
import { useSearchEffect } from "@/hooks/use-overlay-state";
import { CameraCapture, useCameraCapture } from "@/hooks/use-camera-capture";
import PhoneCameraPanel from "./PhoneCameraPanel";
import ActivityIndicator from "@/components/indicators/activity-indicator";
import { Stage, Layer, Rect } from "react-konva";
import type { KonvaEventObject } from "konva/lib/Node";

/** Pixel threshold to distinguish drag from click. */
const DRAG_MIN_PX = 15;

type LiveCameraViewProps = {
  config?: FrigateConfig;
  camera: CameraConfig;
  supportsFullscreen: boolean;
  fullscreen: boolean;
  toggleFullscreen: () => void;
};
export default function LiveCameraView({
  config,
  camera,
  supportsFullscreen,
  fullscreen,
  toggleFullscreen,
}: LiveCameraViewProps) {
  const { t } = useTranslation(["views/live", "components/dialog"]);
  const navigate = useNavigate();
  const { isPortrait } = useMobileOrientation();
  const mainRef = useRef<HTMLDivElement | null>(null);
  const containerRef = useRef<HTMLDivElement>(null);
  const [{ width: windowWidth, height: windowHeight }] =
    useResizeObserver(window);

  // supported features

  // an absent saved stream means auto
  const [pinnedStream, setPinnedStream, streamNameLoaded, clearPinnedStream] =
    useUserPersistence<string>(`${camera.name}-stream`);

  const [
    userPreferredLiveMode,
    setUserPreferredLiveMode,
    userPreferredLiveModeLoaded,
  ] = useUserPersistence<LivePlayerMode>(
    `${camera.name}-preferred-live-mode`,
    "mse",
  );

  const [forceLowBandwidth, setForceLowBandwidth, forceLowBandwidthLoaded] =
    useUserPersistence<boolean>(`${camera.name}-force-low-bandwidth`, false);

  // useUserPersistence seeds state with the defaults and loads asynchronously,
  // so until this is true the values above are not the user's choices.
  const preferencesLoaded =
    streamNameLoaded && userPreferredLiveModeLoaded && forceLowBandwidthLoaded;

  const [debug, setDebug] = useState(false);
  // error fallback latches, layered on top in preferredLiveMode
  const [webRTC, setWebRTC] = useState(false);
  const [lowBandwidth, setLowBandwidth] = useState(false);
  // the last failure was one of the browser, not of the connection
  const [isUnplayable, setIsUnplayable] = useState(false);

  const liveStreams = useMemo(
    () => Object.values(camera.live.streams || {}),
    [camera.live.streams],
  );
  const autoAvailable = liveStreams.length > 1;
  const autoSelected = autoAvailable && pinnedStream == undefined;

  const autoStream = useAutoLiveStream({
    cameraName: camera.name,
    streams: liveStreams,
    selected: autoSelected,
    paused:
      !preferencesLoaded ||
      debug ||
      webRTC ||
      lowBandwidth ||
      (forceLowBandwidth ?? false),
  });
  const {
    handleError: autoHandleError,
    reset: resetAutoStream,
    onHealthSample,
  } = autoStream;

  // the stream actually playing; everything downstream keys off it
  const streamName = autoSelected
    ? autoStream.streamName
    : (pinnedStream ?? liveStreams[0]);

  const selectStream = useCallback(
    (stream: string | undefined) => {
      if (stream == undefined) {
        clearPinnedStream();
      } else {
        setPinnedStream(stream);
      }
    },
    [clearPinnedStream, setPinnedStream],
  );

  const isRestreamed = useMemo(
    () => isRestreamedStream(config, streamName),
    [config, streamName],
  );

  // a pin to a stream no longer in config falls back to auto

  useEffect(() => {
    if (!streamNameLoaded || pinnedStream == undefined) return;

    if (liveStreams.length > 0 && !liveStreams.includes(pinnedStream)) {
      clearPinnedStream();
    }
  }, [streamNameLoaded, liveStreams, pinnedStream, clearPinnedStream]);

  const { data: cameraMetadata, isLoading: cameraMetadataLoading } =
    useSWR<LiveStreamMetadata>(
      isRestreamed ? `go2rtc/streams/${streamName}` : null,
      {
        revalidateOnFocus: false,
        revalidateOnReconnect: false,
        revalidateIfStale: false,
        dedupingInterval: 60000,
      },
    );

  const webRTCAvailability = useWebRTCAvailableForStream(
    cameraMetadata,
    streamName,
  );
  const isWebRTCAvailable = webRTCAvailability.available;

  // "checking" means the probe has not answered yet, and it re-enters that on
  // every mount, so treating it as unavailable downgrades the saved choice.
  const webRTCVerdictPending = webRTCAvailability.reason === "checking";
  const webRTCUsable = isWebRTCAvailable || webRTCVerdictPending;

  // Talking has a connection of its own, so it doesn't matter whether the browser
  // could play the camera's video and sound that way
  const talkAvailable =
    isWebRTCAvailable ||
    webRTCAvailability.reason === "audio-codec" ||
    webRTCAvailability.reason === "video-codec";

  // Resolves the saved preference without overwriting it. Transient error
  // fallbacks layer on top in preferredLiveMode.
  const resolvedUserMode = useMemo<LivePlayerMode>(() => {
    const mseSupported =
      "MediaSource" in window || "ManagedMediaSource" in window;
    if (!isRestreamed) {
      return "jsmpeg";
    }
    // jsmpeg is the force low-bandwidth switch, not a technology choice.
    const requested =
      !userPreferredLiveMode || userPreferredLiveMode === "jsmpeg"
        ? "mse"
        : userPreferredLiveMode;
    if (requested === "webrtc" && !webRTCUsable) {
      return mseSupported ? "mse" : "jsmpeg";
    }
    if (requested === "mse" && !mseSupported) {
      return webRTCUsable ? "webrtc" : "jsmpeg";
    }
    return requested;
  }, [userPreferredLiveMode, webRTCUsable, isRestreamed]);

  const { twoWayAudio: supports2WayTalk, audioOutput: supportsAudioOutput } =
    useMemo(() => detectCameraAudioFeatures(cameraMetadata), [cameraMetadata]);

  // camera enabled state
  const { payload: enabledState } = useEnabledState(camera.name);
  const cameraEnabled = enabledState === "ON";

  // for audio transcriptions

  const { payload: audioTranscriptionState, send: sendTranscription } =
    useAudioTranscriptionState(camera.name);
  const { payload: transcription } = useAudioLiveTranscription(camera.name);
  const transcriptionRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    if (transcription) {
      if (transcriptionRef.current) {
        transcriptionRef.current.scrollTop =
          transcriptionRef.current.scrollHeight;
      }
    }
  }, [transcription]);

  useEffect(() => {
    return () => {
      // disable transcriptions when unmounting
      if (audioTranscriptionState == "ON") sendTranscription("OFF");
    };
  }, [audioTranscriptionState, sendTranscription]);

  // click-to-move / drag-to-zoom overlay for PTZ cameras

  const [clickOverlay, setClickOverlay] = useState(false);
  const clickOverlayRef = useRef<HTMLDivElement>(null);
  const { send: sendPtz } = usePtzCommand(camera.name);

  // drag rectangle state in stage-local coordinates
  const [ptzRect, setPtzRect] = useState<{
    x: number;
    y: number;
    width: number;
    height: number;
  } | null>(null);
  const [isPtzDrawing, setIsPtzDrawing] = useState(false);
  // raw origin to determine drag direction (not min/max corrected)
  const ptzOriginRef = useRef<{ x: number; y: number } | null>(null);

  const [overlaySize] = useResizeObserver(clickOverlayRef);

  const onPtzStageDown = useCallback(
    (e: KonvaEventObject<MouseEvent> | KonvaEventObject<TouchEvent>) => {
      const pos = e.target.getStage()?.getPointerPosition();
      if (pos) {
        setIsPtzDrawing(true);
        ptzOriginRef.current = { x: pos.x, y: pos.y };
        setPtzRect({ x: pos.x, y: pos.y, width: 0, height: 0 });
      }
    },
    [],
  );

  const onPtzStageMove = useCallback(
    (e: KonvaEventObject<MouseEvent> | KonvaEventObject<TouchEvent>) => {
      if (!isPtzDrawing || !ptzRect) return;
      const pos = e.target.getStage()?.getPointerPosition();
      if (pos) {
        setPtzRect({
          ...ptzRect,
          width: pos.x - ptzRect.x,
          height: pos.y - ptzRect.y,
        });
      }
    },
    [isPtzDrawing, ptzRect],
  );

  const onPtzStageUp = useCallback(() => {
    setIsPtzDrawing(false);

    if (!ptzRect || !ptzOriginRef.current || overlaySize.width === 0) {
      setPtzRect(null);
      ptzOriginRef.current = null;
      return;
    }

    const endX = ptzRect.x + ptzRect.width;
    const endY = ptzRect.y + ptzRect.height;
    const distX = Math.abs(ptzRect.width);
    const distY = Math.abs(ptzRect.height);

    if (distX < DRAG_MIN_PX && distY < DRAG_MIN_PX) {
      // click — pan/tilt to point without zoom
      const normX = endX / overlaySize.width;
      const normY = endY / overlaySize.height;
      const pan = (normX - 0.5) * 2;
      const tilt = (0.5 - normY) * 2;
      sendPtz(`move_relative_${pan}_${tilt}`);
    } else {
      // drag — pan/tilt to box center, zoom based on box size
      const origin = ptzOriginRef.current;

      const n0x = Math.min(origin.x, endX) / overlaySize.width;
      const n0y = Math.min(origin.y, endY) / overlaySize.height;
      const n1x = Math.max(origin.x, endX) / overlaySize.width;
      const n1y = Math.max(origin.y, endY) / overlaySize.height;

      let boxW = n1x - n0x;
      let boxH = n1y - n0y;

      // correct box to match camera aspect ratio so zoom is uniform
      const frameAR = overlaySize.width / overlaySize.height;
      const boxAR = boxW / boxH;
      if (boxAR > frameAR) {
        boxH = boxW / frameAR;
      } else {
        boxW = boxH * frameAR;
      }

      const centerX = (n0x + n1x) / 2;
      const centerY = (n0y + n1y) / 2;
      const pan = (centerX - 0.5) * 2;
      const tilt = (0.5 - centerY) * 2;

      // zoom magnitude from box size (small box = more zoom)
      let zoom = Math.max(0.01, Math.min(1, Math.max(boxW, boxH)));
      // drag direction: top-left → bottom-right = zoom in, reverse = zoom out
      const zoomIn = endX > origin.x && endY > origin.y;
      if (!zoomIn) zoom = -zoom;

      sendPtz(`move_relative_${pan}_${tilt}_${zoom}`);
    }

    setPtzRect(null);
    ptzOriginRef.current = null;
  }, [ptzRect, overlaySize, sendPtz]);

  // objects that this device finds in the picture

  const follow = useLiveFollow(
    `${camera.name}-auto-follow`,
    debug || clickOverlay,
  );

  // pip state

  useEffect(() => {
    setPip(document.pictureInPictureElement != null);
    // we know that these deps are correct
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [document.pictureInPictureElement]);

  // playback state

  const [audio, setAudio] = useSessionPersistence("liveAudio", false);

  const [pip, setPip] = useState(false);

  const [playInBackground, setPlayInBackground] = useUserPersistence<boolean>(
    `${camera.name}-background-play`,
    false,
  );

  const [showStats, setShowStats] = useState(false);

  useSearchEffect("debug", (value: string) => {
    if (value === "true") {
      setDebug(true);
    }

    return true;
  });

  const [fullResolution, setFullResolution] = useState<VideoResolutionType>({
    width: 0,
    height: 0,
  });

  const preferredLiveMode = useMemo(() => {
    if (forceLowBandwidth || autoStream.atFloor) {
      return "jsmpeg";
    }

    if (webRTC && isRestreamed && isWebRTCAvailable) {
      return "webrtc";
    }

    if (webRTC && !isRestreamed) {
      return "jsmpeg";
    }

    if (lowBandwidth) {
      return "jsmpeg";
    }

    if (
      !("MediaSource" in window || "ManagedMediaSource" in window) &&
      isWebRTCAvailable
    ) {
      return "webrtc";
    }

    return resolvedUserMode;
  }, [
    lowBandwidth,
    forceLowBandwidth,
    webRTC,
    isRestreamed,
    resolvedUserMode,
    isWebRTCAvailable,
    autoStream.atFloor,
  ]);

  // A latched error fallback would keep overriding the user's new choice.
  useEffect(() => {
    setWebRTC(false);
    setLowBandwidth(false);
  }, [userPreferredLiveMode, streamName, forceLowBandwidth]);

  // A fallback chosen before the verdict arrived was made on incomplete info.
  useEffect(() => {
    if (!webRTCVerdictPending) {
      setLowBandwidth(false);
    }
  }, [webRTCVerdictPending]);

  // It had looked as if there was another way to play it, which there isn't. This has to
  // come after the effect above, as the player that failed wouldn't start again.
  useEffect(() => {
    if (webRTC && isRestreamed && !webRTCUsable) {
      setWebRTC(false);
      setLowBandwidth(true);
    }
  }, [webRTC, isRestreamed, webRTCUsable]);

  const leaveLowBandwidth = useCallback(() => setLowBandwidth(false), []);
  const planRetry = usePlayerRetries(leaveLowBandwidth);
  useEffect(() => {
    if (lowBandwidth && !isUnplayable) {
      planRetry(camera.name);
    }
  }, [lowBandwidth, isUnplayable, planRetry, camera.name]);

  const handleMicrophoneError = useCallback(
    (error: TwoWayTalkError) => {
      toast.error(t(`twoWayTalk.error.${error}`), { position: "top-center" });
    },
    [t],
  );
  const canTalk = supports2WayTalk && talkAvailable && cameraEnabled && !debug;
  const handleSayError = useCallback(
    (error: SayError) => {
      toast.error(t(`remote.say.error.${error}`), { position: "top-center" });
    },
    [t],
  );
  const say = useSay({
    stream: streamName ?? "",
    isPossible: canTalk,
    onError: handleSayError,
  });
  const talk = useTalk({
    stream: streamName ?? "",
    isPossible: canTalk,
    other: { isOn: say.status !== "off" && !say.isHere, stop: say.stop },
    onError: handleMicrophoneError,
  });
  const isTalking = talk.status !== "off";

  // whoever talks also wants to hear the answer
  useEffect(() => {
    if (isTalking) {
      setAudio(true);
    }
  }, [isTalking, setAudio]);

  const hasRemote = camera.onvif.host != "" || supports2WayTalk;
  const [isRemoteOpen, setIsRemoteOpen, isRemoteLoaded] =
    useUserPersistence<boolean>(
      "camera-remote-open",
      // it would cover most of such a small picture
      !isMobileOnly,
    );
  const [isRemoteSetupOpen, setIsRemoteSetupOpen] = useState(false);
  const isAdmin = useIsAdmin();
  const remoteOffer = useRemoteOffer(camera.name, supports2WayTalk);

  useKeyboardListener(["m", "t", "T", "Escape"], (key, modifiers) => {
    if (key === "t" || key === "T") {
      if (!canTalk || modifiers.ctrl) {
        return false;
      }

      if (modifiers.down && !modifiers.repeat) {
        talk.press();
      } else if (!modifiers.down) {
        talk.release();
      }

      return true;
    }

    if (!modifiers.down) {
      return true;
    }

    switch (key) {
      case "m":
        if (supportsAudioOutput) {
          setAudio(!audio);
          return true;
        }
        break;
      case "Escape":
        if (!fullscreen) {
          if (follow.selectedId !== null) {
            follow.select(null);
          } else {
            navigate(-1);
          }

          return true;
        }
        break;
    }

    return false;
  });

  const showHistory = () =>
    navigate("review", {
      state: {
        severity: "alert",
        recording: {
          camera: camera.name,
          startTime: Date.now() / 1000 - 30,
          severity: "alert",
        } as RecordingStartingPoint,
      },
    });
  const canPip = !isIOS && !isFirefox && preferredLiveMode != "jsmpeg";
  const canHear = supportsAudioOutput && preferredLiveMode != "jsmpeg";
  const togglePip = () => {
    if (!pip) {
      setPip(true);
    } else {
      document.exitPictureInPicture();
      setPip(false);
    }
  };
  const capture = useCameraCapture(
    camera,
    isRestreamed ?? false,
    preferredLiveMode,
  );
  const cameraName = useCameraFriendlyName(camera);

  // layout state

  // there's room for words below the picture then
  const isUprightPhone = isMobileOnly && isPortrait && !fullscreen && !debug;

  const windowAspectRatio = useMemo(() => {
    return windowWidth / windowHeight;
  }, [windowWidth, windowHeight]);

  const containerAspectRatio = useMemo(() => {
    if (!containerRef.current) {
      return windowAspectRatio;
    }

    return containerRef.current.clientWidth / containerRef.current.clientHeight;
  }, [windowAspectRatio, containerRef]);

  const cameraAspectRatio = useMemo(() => {
    if (fullResolution.width && fullResolution.height) {
      return fullResolution.width / fullResolution.height;
    } else {
      return camera.detect.width / camera.detect.height;
    }
  }, [camera, fullResolution]);

  const constrainedAspectRatio = useMemo<number>(() => {
    if (isMobile || fullscreen) {
      return cameraAspectRatio;
    } else {
      return containerAspectRatio < cameraAspectRatio
        ? containerAspectRatio
        : cameraAspectRatio;
    }
  }, [cameraAspectRatio, containerAspectRatio, fullscreen]);

  const growClassName = useMemo(() => {
    if (isMobile) {
      if (isUprightPhone) {
        return "absolute inset-0";
      } else if (isPortrait) {
        return "absolute left-0.5 right-0.5 top-[50%] -translate-y-[50%]";
      } else {
        if (cameraAspectRatio > containerAspectRatio) {
          return "p-2 absolute left-0 top-[50%] -translate-y-[50%]";
        } else {
          return "p-2 absolute top-0.5 bottom-0.5 left-[50%] -translate-x-[50%]";
        }
      }
    }

    if (fullscreen) {
      if (cameraAspectRatio > containerAspectRatio) {
        return "absolute inset-x-2 top-[50%] -translate-y-[50%]";
      } else {
        return "absolute inset-y-2 left-[50%] -translate-x-[50%]";
      }
    } else {
      return "absolute top-0.5 bottom-0.5 left-[50%] -translate-x-[50%]";
    }
  }, [
    fullscreen,
    isPortrait,
    isUprightPhone,
    cameraAspectRatio,
    containerAspectRatio,
  ]);

  // On mobile devices that support it, try to orient screen
  // to best fit the camera feed in fullscreen mode
  useEffect(() => {
    // eslint-disable-next-line @typescript-eslint/no-explicit-any
    const screenOrientation = screen.orientation as any;
    if (!screenOrientation?.lock || !screenOrientation?.unlock) {
      // Browser does not support ScreenOrientation APIs that we need
      return;
    }

    if (fullscreen) {
      const orientationForBestFit =
        cameraAspectRatio > 1 ? "landscape" : "portrait";

      // If the current device doesn't support locking orientation,
      // this promise will reject with an error that we can ignore
      screenOrientation.lock(orientationForBestFit).catch(() => {});
    }

    return () => screenOrientation.unlock();
  }, [fullscreen, cameraAspectRatio]);

  const handleError = useCallback(
    (e: LivePlayerError) => {
      if (e) {
        // WebRTC is only tried after that, and can't play it either then
        setIsUnplayable(
          (was) => e === "mse-codec" || (was && preferredLiveMode === "webrtc"),
        );

        if (e === "mse-codec") {
          toast.info(t("stream.unplayable.title"), {
            id: "unplayable-stream",
            position: "top-center",
            description: t("stream.unplayable.description"),
            duration: 10_000,
          });
        }

        // auto answers congestion and codec failures with a lower stream
        if (autoHandleError(e)) {
          return;
        }

        // WebRTC can now be the user's own choice, so the fallback flag no
        // longer implies untried: hopping to the mode that just failed sticks.
        if (preferredLiveMode !== "webrtc" && webRTCUsable) {
          setWebRTC(true);
        } else {
          setWebRTC(false);
          setLowBandwidth(true);
        }
      }
    },
    [autoHandleError, preferredLiveMode, webRTCUsable, t],
  );

  const resetStream = useCallback(() => {
    setLowBandwidth(false);
    resetAutoStream();
  }, [resetAutoStream]);

  const remoteOf = (layout: "card" | "wide") => (
    <CameraRemote
      layout={layout}
      camera={camera.name}
      isMovable={camera.onvif.host != ""}
      talk={supports2WayTalk ? talk : null}
      say={say}
      canTalk={canTalk}
      onSetUpTalk={
        remoteOffer.hasTalkButton ? () => setIsRemoteSetupOpen(true) : null
      }
      isOpen={(layout === "wide" || isRemoteOpen) ?? false}
      disabled={!cameraEnabled || debug}
      clickOverlay={clickOverlay}
      setClickOverlay={setClickOverlay}
    />
  );

  return (
    <TransformWrapper
      {...follow.wrapperProps}
      minScale={1.0}
      wheel={{ smoothStep: 0.005 }}
      disabled={debug || clickOverlay}
      panning={{ disabled: clickOverlay }}
    >
      <Toaster position="top-center" closeButton={true} />
      <div
        ref={mainRef}
        className={
          fullscreen
            ? `fixed inset-0 z-30 bg-black`
            : cn(
                "flex size-full flex-col p-2",
                isMobile && "landscape:flex-row landscape:gap-1",
                isUprightPhone && "p-0",
              )
        }
      >
        <div
          className={
            fullscreen
              ? `absolute right-32 top-1 z-40 max-w-[calc(100%-8.5rem)] ${isMobile ? "landscape:bottom-1 landscape:left-2 landscape:right-auto landscape:top-auto" : ""}`
              : cn(
                  "flex w-full flex-row items-center justify-between",
                  isUprightPhone && "gap-2 px-2",
                  isMobile &&
                    "h-12 landscape:h-full landscape:w-12 landscape:flex-col",
                  // it's too low to have all buttons below each other
                  isMobileOnly &&
                    "landscape:w-auto landscape:flex-row landscape:items-start landscape:gap-2",
                  // a narrow window has more than one line of buttons
                  !isMobile && "min-h-12 shrink-0 flex-wrap gap-2 pb-2",
                )
          }
        >
          {!fullscreen ? (
            <div
              className={cn(
                "flex items-center gap-2",
                isMobile && "landscape:flex-col",
                isUprightPhone && "min-w-0 flex-1",
              )}
            >
              <Button
                className={`flex items-center gap-2.5 rounded-lg`}
                aria-label={t("label.back", { ns: "common" })}
                size="sm"
                onClick={() => navigate(-1)}
              >
                <IoMdArrowRoundBack className="size-5 text-secondary-foreground" />
                {isDesktop && (
                  <div className="hidden text-primary lg:block">
                    {t("button.back", { ns: "common" })}
                  </div>
                )}
              </Button>
              {isUprightPhone ? (
                <h1 className="truncate text-lg font-medium text-primary smart-capitalize">
                  {cameraName}
                </h1>
              ) : (
                <>
                  <Button
                    className="flex items-center gap-2.5 rounded-lg"
                    aria-label={t("history.label")}
                    size="sm"
                    onClick={showHistory}
                  >
                    <LuHistory className="size-5 text-secondary-foreground" />
                    {isDesktop && (
                      <div className="hidden text-primary lg:block">
                        {t("button.history", { ns: "common" })}
                      </div>
                    )}
                  </Button>
                  <Button
                    className="flex items-center gap-2.5 rounded-lg"
                    aria-label={t("paths.label")}
                    size="sm"
                    onClick={() =>
                      navigate(linkToPaths({ camera: camera.name }))
                    }
                  >
                    <LuRoute className="size-5 text-secondary-foreground" />
                    {isDesktop && (
                      <div className="hidden text-primary lg:block">
                        {t("menu.paths", { ns: "common" })}
                      </div>
                    )}
                  </Button>
                </>
              )}
            </div>
          ) : (
            <div />
          )}
          <div
            className={cn(
              "flex flex-row items-center gap-2 *:rounded-lg",
              isMobile ? "landscape:flex-col" : "ml-auto flex-wrap justify-end",
              // level with the larger buttons beside them
              isMobileOnly &&
                !fullscreen &&
                "md:landscape:gap-3 md:landscape:py-0.5",
            )}
          >
            {fullscreen && (
              <Button
                className="bg-gray-500 bg-gradient-to-br from-gray-400 to-gray-500 text-primary"
                aria-label={t("label.back", { ns: "common" })}
                size="sm"
                onClick={() => navigate(-1)}
              >
                <IoMdArrowRoundBack className="size-5 text-secondary-foreground" />
                {isDesktop && (
                  <div className="hidden text-secondary-foreground lg:block">
                    {t("button.back", { ns: "common" })}
                  </div>
                )}
              </Button>
            )}
            {supportsFullscreen && !isUprightPhone && (
              <CameraFeatureToggle
                className="p-2 md:p-0"
                variant={fullscreen ? "overlay" : "primary"}
                Icon={fullscreen ? FaCompress : FaExpand}
                isActive={fullscreen}
                disabled={debug}
                title={
                  fullscreen
                    ? t("button.close", { ns: "common" })
                    : t("button.fullscreen", { ns: "common" })
                }
                onClick={toggleFullscreen}
              />
            )}
            {canPip && !isUprightPhone && (
              <CameraFeatureToggle
                className="p-2 md:p-0"
                variant={fullscreen ? "overlay" : "primary"}
                Icon={LuPictureInPicture}
                isActive={pip}
                title={
                  pip
                    ? t("button.close", { ns: "common" })
                    : t("button.pictureInPicture", { ns: "common" })
                }
                onClick={togglePip}
                disabled={!cameraEnabled || debug}
              />
            )}
            {(hasRemote || isAdmin) && !isUprightPhone && (
              <CameraFeatureToggle
                className="p-2 md:p-0"
                variant={fullscreen ? "overlay" : "primary"}
                Icon={TbDeviceRemote}
                isActive={hasRemote && (isRemoteOpen ?? false)}
                title={
                  !hasRemote
                    ? t("remote.find")
                    : supports2WayTalk && !talkAvailable
                      ? t("twoWayTalk.requiresWebRTC")
                      : isRemoteOpen
                        ? t("remote.hide")
                        : t("remote.show")
                }
                onClick={() =>
                  hasRemote
                    ? setIsRemoteOpen(!isRemoteOpen)
                    : setIsRemoteSetupOpen(true)
                }
                // a click before that would be lost
                disabled={!cameraEnabled || debug || !isRemoteLoaded}
              />
            )}
            {!canHear && isAdmin && !isUprightPhone && (
              <CameraFeatureToggle
                className="p-2 md:p-0"
                variant={fullscreen ? "overlay" : "primary"}
                Icon={GiSpeakerOff}
                isActive={false}
                title={t("remote.whyNoSound")}
                onClick={() => setIsRemoteSetupOpen(true)}
                disabled={!cameraEnabled || debug}
              />
            )}
            {canHear && !isUprightPhone && (
              <CameraFeatureToggle
                className="p-2 md:p-0"
                variant={fullscreen ? "overlay" : "primary"}
                Icon={audio ? GiSpeaker : GiSpeakerOff}
                isActive={audio ?? false}
                title={
                  audio
                    ? t("cameraAudio.disable", { ns: "views/live" })
                    : t("cameraAudio.enable", { ns: "views/live" })
                }
                onClick={() => setAudio(!audio)}
                disabled={!cameraEnabled || debug}
              />
            )}
            {isDesktop && !fullscreen && (
              <FollowToggle
                variant="toolbar"
                camera={camera.name}
                follow={follow}
                disabled={!cameraEnabled || debug || clickOverlay}
              />
            )}
            {isDesktop && !fullscreen && (
              <SmoothToggle
                variant="toolbar"
                disabled={!cameraEnabled || debug}
              />
            )}
            <FrigateCameraFeatures
              camera={camera}
              recordingEnabled={camera.record.enabled_in_config}
              audioDetectEnabled={camera.audio.enabled_in_config}
              autotrackingEnabled={camera.onvif.autotracking.enabled_in_config}
              transcriptionEnabled={
                camera.audio_transcription.enabled_in_config
              }
              fullscreen={fullscreen}
              pinnedStream={pinnedStream}
              playingStream={streamName ?? ""}
              autoAvailable={autoAvailable}
              autoReason={autoStream.reason}
              onSelectStream={selectStream}
              userPreferredLiveMode={resolvedUserMode}
              setUserPreferredLiveMode={setUserPreferredLiveMode}
              forceLowBandwidth={forceLowBandwidth ?? false}
              setForceLowBandwidth={setForceLowBandwidth}
              preferredLiveMode={preferredLiveMode}
              playInBackground={playInBackground ?? false}
              setPlayInBackground={setPlayInBackground}
              showStats={showStats}
              setShowStats={setShowStats}
              isRestreamed={isRestreamed ?? false}
              isWebRTCAvailable={isWebRTCAvailable}
              webRTCUnavailableReason={webRTCAvailability.reason}
              onResetStream={resetStream}
              isUnplayable={isUnplayable}
              supportsAudioOutput={supportsAudioOutput}
              onCheckSound={() => setIsRemoteSetupOpen(true)}
              supports2WayTalk={supports2WayTalk}
              streamMetadataLoading={cameraMetadataLoading}
              cameraEnabled={cameraEnabled}
              debug={debug}
              setDebug={setDebug}
              capture={capture}
            />
          </div>
        </div>
        {!debug ? (
          <div
            id="player-container"
            className={cn(
              "relative",
              isUprightPhone
                ? "mx-auto w-[min(100%,calc(50dvh*var(--camera-aspect)))] shrink-0"
                : "size-full",
            )}
            style={
              isUprightPhone
                ? ({
                    aspectRatio: cameraAspectRatio,
                    "--camera-aspect": cameraAspectRatio,
                  } as React.CSSProperties)
                : undefined
            }
            ref={containerRef}
          >
            <TransformComponent
              wrapperStyle={{
                width: "100%",
                height: "100%",
              }}
              contentStyle={{
                position: "relative",
                width: "100%",
                height: "100%",
                padding: isUprightPhone ? 0 : "8px",
              }}
            >
              <div
                className={cn(
                  "flex flex-col items-center justify-center",
                  growClassName,
                )}
                ref={clickOverlayRef}
                style={
                  {
                    aspectRatio: constrainedAspectRatio,
                    "--camera-aspect": cameraAspectRatio,
                  } as React.CSSProperties
                }
              >
                {clickOverlay && overlaySize.width > 0 && (
                  <div
                    className="absolute z-40 cursor-crosshair"
                    style={{
                      width: overlaySize.width,
                      height: overlaySize.height,
                    }}
                  >
                    <Stage
                      width={overlaySize.width}
                      height={overlaySize.height}
                      onMouseDown={onPtzStageDown}
                      onMouseMove={onPtzStageMove}
                      onMouseUp={onPtzStageUp}
                      onTouchStart={onPtzStageDown}
                      onTouchMove={onPtzStageMove}
                      onTouchEnd={onPtzStageUp}
                    >
                      <Layer>
                        {ptzRect && (
                          <Rect
                            x={ptzRect.x}
                            y={ptzRect.y}
                            width={ptzRect.width}
                            height={ptzRect.height}
                            stroke="white"
                            strokeWidth={2}
                            dash={[6, 4]}
                            opacity={0.8}
                          />
                        )}
                      </Layer>
                    </Stage>
                  </div>
                )}
                <LivePlayer
                  key={camera.name}
                  className={cn(
                    "aspect-[var(--camera-aspect)]",
                    (fullscreen || isUprightPhone) &&
                      "rounded-none md:rounded-none",
                  )}
                  windowVisible
                  showStillWithoutActivity={false}
                  alwaysShowCameraName={false}
                  cameraConfig={camera}
                  // otherwise the camera would hear itself
                  playAudio={audio && !talk.isHeld}
                  playInBackground={playInBackground ?? false}
                  showStats={showStats}
                  iOSCompatFullScreen={isIOS}
                  preferredLiveMode={preferredLiveMode}
                  autoLive={preferencesLoaded}
                  useWebGL={true}
                  streamName={streamName ?? ""}
                  pip={pip}
                  containerRef={containerRef}
                  setFullResolution={setFullResolution}
                  onError={handleError}
                  onResetLiveMode={leaveLowBandwidth}
                  onHealthSample={autoSelected ? onHealthSample : undefined}
                  streamAuto={autoSelected}
                  selectedObject={follow.selectedId ?? undefined}
                  onSelectObject={
                    // there, a click moves the camera
                    clickOverlay ? undefined : follow.select
                  }
                  onPictureChange={follow.setPicture}
                  onLiveObjects={follow.setLiveObjects}
                />
              </div>
            </TransformComponent>
            {isUprightPhone ? (
              <ZoomMap
                className="absolute bottom-2 left-2 z-40 items-end"
                follow={follow}
              />
            ) : (
              <LiveDetectionOverlay
                className={cn(
                  "absolute inset-3 z-40",
                  // the buttons are there
                  fullscreen &&
                    isMobile &&
                    "top-14 landscape:left-16 landscape:top-3",
                  "flex-col",
                )}
                camera={camera.name}
                follow={follow}
                // on such a small picture, the remote needs their place
                hasControls={
                  (isMobile || fullscreen) &&
                  !(
                    isMobileOnly &&
                    !isUprightPhone &&
                    isRemoteOpen &&
                    hasRemote
                  )
                }
                isBlocked={!cameraEnabled || clickOverlay}
              />
            )}
            {camera?.audio?.enabled_in_config &&
              audioTranscriptionState == "ON" &&
              transcription != null && (
                <div
                  ref={transcriptionRef}
                  className="scrollbar-container absolute bottom-4 left-1/2 max-h-[15vh] w-[75%] -translate-x-1/2 overflow-y-auto rounded-lg bg-black/70 p-2 text-white md:w-[50%]"
                >
                  {transcription}
                </div>
              )}
          </div>
        ) : (
          <TransformComponent
            wrapperStyle={{
              width: "100%",
              height: "100%",
            }}
            contentStyle={{
              position: "relative",
              width: "100%",
              height: "100%",
            }}
          >
            <ObjectSettingsView selectedCamera={camera.name} />
          </TransformComponent>
        )}
        {isUprightPhone && (
          <PhoneCameraPanel
            camera={camera}
            follow={follow}
            isBlocked={!cameraEnabled || clickOverlay}
            isOff={!cameraEnabled}
            sound={
              canHear
                ? { isOn: audio ?? false, toggle: () => setAudio(!audio) }
                : isAdmin
                  ? { isOn: false, toggle: () => setIsRemoteSetupOpen(true) }
                  : null
            }
            pip={canPip ? { isOn: pip, toggle: togglePip } : null}
            onFullscreen={supportsFullscreen ? toggleFullscreen : null}
            capture={capture}
            onHistory={showHistory}
          >
            {remoteOf("wide")}
            <RemoteOffer
              className="rounded-lg bg-secondary p-3 [&:not(:first-child)]:mt-3"
              offer={remoteOffer}
              onSetUp={() => setIsRemoteSetupOpen(true)}
            />
          </PhoneCameraPanel>
        )}
      </div>
      {!isUprightPhone && (
        <div
          className={cn(
            "pointer-events-none absolute bottom-4 right-4 z-40 flex max-w-[calc(100%-2rem)] flex-col items-end gap-2 *:pointer-events-auto",
            // the picture of a phone has other buttons at the bottom
            isMobileOnly && "top-4",
            fullscreen && "fixed",
          )}
        >
          <RemoteOffer
            className="max-w-md rounded-2xl bg-background/85 p-3 pl-4 shadow-lg backdrop-blur-sm"
            offer={remoteOffer}
            onSetUp={() => setIsRemoteSetupOpen(true)}
          />
          <div className="mt-auto max-w-full empty:hidden">
            {remoteOf("card")}
          </div>
        </div>
      )}
      <RemoteSetup
        camera={camera.name}
        name={cameraName}
        isHeard={canHear}
        isOpen={isRemoteSetupOpen}
        onClose={() => setIsRemoteSetupOpen(false)}
      />
    </TransformWrapper>
  );
}

type FrigateCameraFeaturesProps = {
  camera: CameraConfig;
  recordingEnabled: boolean;
  audioDetectEnabled: boolean;
  autotrackingEnabled: boolean;
  transcriptionEnabled: boolean;
  fullscreen: boolean;
  pinnedStream: string | undefined;
  playingStream: string;
  autoAvailable: boolean;
  autoReason?: LiveAutoReason;
  /** The browser doesn't know the video's format. */
  isUnplayable: boolean;
  onSelectStream: (stream: string | undefined) => void;
  userPreferredLiveMode: LivePlayerMode;
  setUserPreferredLiveMode: (value: LivePlayerMode | undefined) => void;
  forceLowBandwidth: boolean;
  setForceLowBandwidth: (value: boolean | undefined) => void;
  preferredLiveMode: LivePlayerMode;
  playInBackground: boolean;
  setPlayInBackground: (value: boolean | undefined) => void;
  showStats: boolean;
  setShowStats: (value: boolean) => void;
  isRestreamed: boolean;
  isWebRTCAvailable: boolean;
  webRTCUnavailableReason?: WebRTCUnavailableReason;
  onResetStream: () => void;
  supportsAudioOutput: boolean;
  onCheckSound: () => void;
  supports2WayTalk: boolean;
  streamMetadataLoading: boolean;
  cameraEnabled: boolean;
  debug: boolean;
  setDebug: (debug: boolean) => void;
  capture: CameraCapture;
};
function FrigateCameraFeatures({
  camera,
  recordingEnabled,
  audioDetectEnabled,
  autotrackingEnabled,
  transcriptionEnabled,
  fullscreen,
  pinnedStream,
  playingStream,
  autoAvailable,
  autoReason,
  isUnplayable,
  onSelectStream,
  userPreferredLiveMode,
  setUserPreferredLiveMode,
  forceLowBandwidth,
  setForceLowBandwidth,
  preferredLiveMode,
  playInBackground,
  setPlayInBackground,
  showStats,
  setShowStats,
  isRestreamed,
  isWebRTCAvailable,
  webRTCUnavailableReason,
  onResetStream,
  supportsAudioOutput,
  onCheckSound,
  supports2WayTalk,
  streamMetadataLoading,
  cameraEnabled,
  debug,
  setDebug,
  capture,
}: FrigateCameraFeaturesProps) {
  const { t } = useTranslation(["views/live", "components/dialog"]);
  const { getLocaleDocUrl } = useDocDomain();
  const settingsTitle = t("cameraSettings.title", {
    camera: useCameraFriendlyName(camera),
  });

  const { payload: detectState, send: sendDetect } = useDetectState(
    camera.name,
  );
  const { payload: enabledState, send: sendEnabled } = useEnabledState(
    camera.name,
  );
  const { payload: recordState, send: sendRecord } = useRecordingsState(
    camera.name,
  );
  const { payload: snapshotState, send: sendSnapshot } = useSnapshotsState(
    camera.name,
  );
  const { payload: audioState, send: sendAudio } = useAudioState(camera.name);
  const { payload: autotrackingState, send: sendAutotracking } =
    useAutotrackingState(camera.name);
  const { payload: transcriptionState, send: sendTranscription } =
    useAudioTranscriptionState(camera.name);

  // roles

  const isAdmin = useIsAdmin();

  const {
    isRecording,
    toggleRecording: handleEventButtonClick,
    isSnapshotLoading,
    takeSnapshot: handleSnapshotClick,
  } = capture;

  // desktop shows icons part of row
  if (isDesktop || isTablet) {
    return (
      <>
        {isAdmin && (
          <>
            <CameraFeatureToggle
              className="p-2 md:p-0"
              variant={fullscreen ? "overlay" : "primary"}
              Icon={enabledState == "ON" ? LuPower : LuPowerOff}
              isActive={enabledState == "ON"}
              title={
                enabledState == "ON" ? t("camera.turnOff") : t("camera.turnOn")
              }
              onClick={() => sendEnabled(enabledState == "ON" ? "OFF" : "ON")}
              disabled={debug}
            />
            <CameraFeatureToggle
              className="p-2 md:p-0"
              variant={fullscreen ? "overlay" : "primary"}
              Icon={detectState == "ON" ? MdPersonSearch : MdPersonOff}
              isActive={detectState == "ON"}
              title={
                detectState == "ON" ? t("detect.disable") : t("detect.enable")
              }
              onClick={() => sendDetect(detectState == "ON" ? "OFF" : "ON")}
              disabled={!cameraEnabled}
            />
            <CameraFeatureToggle
              className="p-2 md:p-0"
              variant={fullscreen ? "overlay" : "primary"}
              Icon={recordState == "ON" ? LuVideo : LuVideoOff}
              isActive={recordState == "ON"}
              title={
                recordState == "ON"
                  ? t("recording.disable")
                  : camera.record.enabled_in_config
                    ? t("recording.enable")
                    : t("recording.disabledInConfig")
              }
              onClick={() => sendRecord(recordState == "ON" ? "OFF" : "ON")}
              disabled={!cameraEnabled || !camera.record.enabled_in_config}
            />
            <CameraFeatureToggle
              className="p-2 md:p-0"
              variant={fullscreen ? "overlay" : "primary"}
              Icon={snapshotState == "ON" ? MdPhotoCamera : MdNoPhotography}
              isActive={snapshotState == "ON"}
              title={
                snapshotState == "ON"
                  ? t("snapshots.disable")
                  : t("snapshots.enable")
              }
              onClick={() => sendSnapshot(snapshotState == "ON" ? "OFF" : "ON")}
              disabled={!cameraEnabled}
            />
            {audioDetectEnabled && (
              <CameraFeatureToggle
                className="p-2 md:p-0"
                variant={fullscreen ? "overlay" : "primary"}
                Icon={audioState == "ON" ? LuEar : LuEarOff}
                isActive={audioState == "ON"}
                title={
                  audioState == "ON"
                    ? t("audioDetect.disable")
                    : t("audioDetect.enable")
                }
                onClick={() => sendAudio(audioState == "ON" ? "OFF" : "ON")}
                disabled={!cameraEnabled}
              />
            )}
            {audioDetectEnabled && transcriptionEnabled && (
              <CameraFeatureToggle
                className="p-2 md:p-0"
                variant={fullscreen ? "overlay" : "primary"}
                Icon={
                  transcriptionState == "ON"
                    ? MdClosedCaption
                    : MdClosedCaptionDisabled
                }
                isActive={transcriptionState == "ON"}
                title={
                  transcriptionState == "ON"
                    ? t("transcription.disable")
                    : t("transcription.enable")
                }
                onClick={() =>
                  sendTranscription(transcriptionState == "ON" ? "OFF" : "ON")
                }
                disabled={!cameraEnabled || audioState == "OFF"}
              />
            )}
            {autotrackingEnabled && (
              <CameraFeatureToggle
                className="p-2 md:p-0"
                variant={fullscreen ? "overlay" : "primary"}
                Icon={
                  autotrackingState == "ON" ? TbViewfinder : TbViewfinderOff
                }
                isActive={autotrackingState == "ON"}
                title={
                  autotrackingState == "ON"
                    ? t("autotracking.disable")
                    : t("autotracking.enable")
                }
                onClick={() =>
                  sendAutotracking(autotrackingState == "ON" ? "OFF" : "ON")
                }
                disabled={!cameraEnabled}
              />
            )}
          </>
        )}
        <CameraFeatureToggle
          className={cn(
            "p-2 md:p-0",
            isRecording && "animate-pulse bg-red-500 hover:bg-red-600",
          )}
          variant={fullscreen ? "overlay" : "primary"}
          Icon={isRecording ? TbRecordMail : TbRecordMailOff}
          isActive={isRecording}
          title={t("manualRecording." + (isRecording ? "end" : "start"))}
          onClick={handleEventButtonClick}
          disabled={!cameraEnabled || debug}
        />
        <CameraFeatureToggle
          className="p-2 md:p-0"
          variant={fullscreen ? "overlay" : "primary"}
          Icon={TbCameraDown}
          isActive={false}
          title={t("snapshot.takeSnapshot")}
          onClick={handleSnapshotClick}
          disabled={!cameraEnabled || debug || isSnapshotLoading}
          loading={isSnapshotLoading}
        />
        {!fullscreen && (
          <DropdownMenu>
            <DropdownMenuTrigger aria-label={settingsTitle}>
              <div
                className={cn(
                  "flex flex-col items-center justify-center rounded-lg bg-secondary p-2 text-secondary-foreground md:p-0",
                )}
              >
                <FaCog
                  className={"size-5 text-secondary-foreground md:m-[6px]"}
                />
              </div>
            </DropdownMenuTrigger>
            <DropdownMenuContent className="max-w-96">
              <div className="flex flex-col gap-5 p-4">
                {!isRestreamed && (
                  <div className="flex flex-col gap-2">
                    <Label>
                      {t("streaming.label", { ns: "components/dialog" })}
                    </Label>
                    <div className="flex flex-row items-center gap-1 text-sm text-muted-foreground">
                      <LuX className="size-4 text-danger" />
                      <div>
                        {t("streaming.restreaming.disabled", {
                          ns: "components/dialog",
                        })}
                      </div>
                      <Popover>
                        <PopoverTrigger asChild>
                          <div className="cursor-pointer p-0">
                            <LuInfo className="size-4" />
                            <span className="sr-only">
                              {t("button.info", { ns: "common" })}
                            </span>
                          </div>
                        </PopoverTrigger>
                        <PopoverContent className="w-80 text-xs">
                          {t("streaming.restreaming.desc.title", {
                            ns: "components/dialog",
                          })}
                          <div className="mt-2 flex items-center text-primary">
                            <Link
                              to={getLocaleDocUrl("configuration/live")}
                              target="_blank"
                              rel="noopener noreferrer"
                              className="inline"
                            >
                              {t("readTheDocumentation", { ns: "common" })}
                              <LuExternalLink className="ml-2 inline-flex size-3" />
                            </Link>
                          </div>
                        </PopoverContent>
                      </Popover>
                    </div>
                  </div>
                )}
                {isRestreamed &&
                  Object.values(camera.live.streams).length > 0 && (
                    <div className="flex flex-col gap-1">
                      <Label htmlFor="streaming-method">
                        {t("stream.title")}
                      </Label>
                      <LiveStreamSelect
                        streams={camera.live.streams}
                        pinnedStream={pinnedStream}
                        playingStream={playingStream}
                        autoAvailable={autoAvailable}
                        autoReason={autoReason}
                        onSelect={onSelectStream}
                        onRetry={onResetStream}
                        disabled={debug || forceLowBandwidth}
                      />

                      {debug && (
                        <div className="flex flex-row items-center gap-1 text-sm text-muted-foreground">
                          <>
                            <LuX className="size-8 text-danger" />
                            <div>{t("stream.debug.picker")}</div>
                          </>
                        </div>
                      )}

                      {preferredLiveMode != "jsmpeg" &&
                        !debug &&
                        isRestreamed && (
                          <div className="flex flex-row items-center gap-1 text-sm text-muted-foreground">
                            {streamMetadataLoading ? (
                              <>
                                <ActivityIndicator className="size-4" />
                                <div>{t("stream.metadata.loading")}</div>
                              </>
                            ) : supportsAudioOutput ? (
                              <>
                                <LuCheck className="size-4 text-success" />
                                <div>{t("stream.audio.available")}</div>
                              </>
                            ) : (
                              <>
                                <LuX className="size-4 text-danger" />
                                <div>{t("stream.audio.unavailable")}</div>
                                <Popover>
                                  <PopoverTrigger asChild>
                                    <div className="cursor-pointer p-0">
                                      <LuInfo className="size-4" />
                                      <span className="sr-only">
                                        {t("button.info", { ns: "common" })}
                                      </span>
                                    </div>
                                  </PopoverTrigger>
                                  <PopoverContent className="w-80 text-xs">
                                    {t("stream.audio.tips.title")}
                                    <div className="mt-2 flex items-center text-primary">
                                      <Link
                                        to={getLocaleDocUrl(
                                          "configuration/live",
                                        )}
                                        target="_blank"
                                        rel="noopener noreferrer"
                                        className="inline"
                                      >
                                        {t("readTheDocumentation", {
                                          ns: "common",
                                        })}
                                        <LuExternalLink className="ml-2 inline-flex size-3" />
                                      </Link>
                                    </div>
                                  </PopoverContent>
                                </Popover>
                              </>
                            )}
                            {isAdmin && (
                              <Button
                                className="ml-2"
                                size="xs"
                                onClick={onCheckSound}
                              >
                                {t("sound.start", { ns: "components/camera" })}
                              </Button>
                            )}
                          </div>
                        )}
                      {preferredLiveMode != "jsmpeg" &&
                        !debug &&
                        isRestreamed &&
                        supportsAudioOutput && (
                          <div className="flex flex-row items-center gap-1 text-sm text-muted-foreground">
                            {supports2WayTalk ? (
                              <>
                                <LuCheck className="size-4 text-success" />
                                <div>{t("stream.twoWayTalk.available")}</div>
                              </>
                            ) : (
                              <>
                                <LuX className="size-4 text-danger" />
                                <div>{t("stream.twoWayTalk.unavailable")}</div>
                                <Popover>
                                  <PopoverTrigger asChild>
                                    <div className="cursor-pointer p-0">
                                      <LuInfo className="size-4" />
                                      <span className="sr-only">
                                        {t("button.info", { ns: "common" })}
                                      </span>
                                    </div>
                                  </PopoverTrigger>
                                  <PopoverContent className="w-80 text-xs">
                                    {t("stream.twoWayTalk.tips")}
                                    <div className="mt-2 flex items-center text-primary">
                                      <Link
                                        to={getLocaleDocUrl(
                                          "configuration/live/#webrtc-extra-configuration",
                                        )}
                                        target="_blank"
                                        rel="noopener noreferrer"
                                        className="inline"
                                      >
                                        {t("readTheDocumentation", {
                                          ns: "common",
                                        })}
                                        <LuExternalLink className="ml-2 inline-flex size-3" />
                                      </Link>
                                    </div>
                                  </PopoverContent>
                                </Popover>
                              </>
                            )}
                          </div>
                        )}

                      {preferredLiveMode == "jsmpeg" &&
                        userPreferredLiveMode != "jsmpeg" &&
                        !forceLowBandwidth &&
                        !debug &&
                        isRestreamed && (
                          <div className="flex flex-col items-center gap-3">
                            <div className="flex flex-row items-center gap-2">
                              <IoIosWarning className="mr-1 size-8 text-danger" />

                              <p className="text-sm">
                                {t(
                                  isUnplayable
                                    ? "stream.unplayable.tips"
                                    : "stream.lowBandwidth.tips",
                                )}
                              </p>
                            </div>
                            <Button
                              className={`flex items-center gap-2.5 rounded-lg`}
                              aria-label={t("stream.lowBandwidth.resetStream")}
                              variant="outline"
                              size="sm"
                              onClick={onResetStream}
                            >
                              <MdOutlineRestartAlt className="size-5 text-primary-variant" />
                              <div className="text-primary-variant">
                                {t("stream.lowBandwidth.resetStream")}
                              </div>
                            </Button>
                          </div>
                        )}
                    </div>
                  )}
                {isRestreamed &&
                  Object.values(camera.live.streams).length > 0 && (
                    <div className="flex flex-col gap-1">
                      <Label htmlFor="streaming-mode">{t("stream.mode")}</Label>
                      <StreamTechnologySelect
                        value={userPreferredLiveMode}
                        onValueChange={setUserPreferredLiveMode}
                        isWebRTCAvailable={isWebRTCAvailable}
                        webRTCUnavailableReason={webRTCUnavailableReason}
                        disabled={debug || forceLowBandwidth}
                      />
                      {debug ? (
                        <div className="flex flex-row items-center gap-1 text-sm text-muted-foreground">
                          <LuX className="size-4 text-danger" />
                          <div>{t("stream.debug.technology")}</div>
                        </div>
                      ) : (
                        <p className="text-sm text-muted-foreground">
                          {t("stream.technology.description")}
                        </p>
                      )}
                    </div>
                  )}
                {isRestreamed &&
                  Object.values(camera.live.streams).length > 0 && (
                    <div className="flex flex-col gap-1">
                      <div className="flex items-center justify-between">
                        <Label
                          className="mx-0 cursor-pointer text-primary"
                          htmlFor="forcelowbandwidth"
                        >
                          {t("stream.lowBandwidth.force.label")}
                        </Label>
                        <Switch
                          className="ml-1"
                          id="forcelowbandwidth"
                          disabled={debug}
                          checked={forceLowBandwidth}
                          onCheckedChange={(checked) =>
                            setForceLowBandwidth(checked)
                          }
                        />
                      </div>
                      <p className="text-sm text-muted-foreground">
                        {t("stream.lowBandwidth.force.desc")}
                      </p>
                    </div>
                  )}

                {isRestreamed && (
                  <div className="flex flex-col gap-1">
                    <div className="flex items-center justify-between">
                      <Label
                        className="mx-0 cursor-pointer text-primary"
                        htmlFor="backgroundplay"
                      >
                        {t("stream.playInBackground.label")}
                      </Label>
                      <Switch
                        className="ml-1"
                        id="backgroundplay"
                        disabled={debug}
                        checked={playInBackground}
                        onCheckedChange={(checked) =>
                          setPlayInBackground(checked)
                        }
                      />
                    </div>
                    <p className="text-sm text-muted-foreground">
                      {t("stream.playInBackground.tips")}
                    </p>
                  </div>
                )}
                <div className="flex flex-col gap-1">
                  <div className="flex items-center justify-between">
                    <Label
                      className="mx-0 cursor-pointer text-primary"
                      htmlFor="showstats"
                    >
                      {t("streaming.showStats.label", {
                        ns: "components/dialog",
                      })}
                    </Label>
                    <Switch
                      className="ml-1"
                      id="showstats"
                      disabled={debug}
                      checked={showStats}
                      onCheckedChange={(checked) => setShowStats(checked)}
                    />
                  </div>
                  <p className="text-sm text-muted-foreground">
                    {t("streaming.showStats.desc", {
                      ns: "components/dialog",
                    })}
                  </p>
                </div>
                <div className="flex flex-col gap-1">
                  <div className="flex items-center justify-between">
                    <Label
                      className="mx-0 cursor-pointer text-primary"
                      htmlFor="debug"
                    >
                      {t("streaming.debugView", {
                        ns: "components/dialog",
                      })}
                    </Label>
                    <Switch
                      className="ml-1"
                      id="debug"
                      checked={debug}
                      onCheckedChange={(checked) => setDebug(checked)}
                    />
                  </div>
                </div>
              </div>
            </DropdownMenuContent>
          </DropdownMenu>
        )}
      </>
    );
  }

  // mobile doesn't show settings in fullscreen view
  if (fullscreen) {
    return;
  }

  return (
    <Drawer>
      <DrawerTrigger aria-label={settingsTitle}>
        <CameraFeatureToggle
          className="p-2 md:p-0"
          variant="primary"
          Icon={FaCog}
          isActive={false}
          title={settingsTitle}
        />
      </DrawerTrigger>
      <DrawerContent className="max-h-[75dvh] overflow-hidden rounded-2xl">
        <div className="scrollbar-container mt-2 flex h-auto flex-col gap-2 overflow-y-auto px-2 py-4">
          <>
            <div className="mb-3 flex flex-col gap-5">
              {!isRestreamed && (
                <div className="flex flex-col gap-2 p-2">
                  <Label>{t("stream.title")}</Label>
                  <div className="flex flex-row items-center gap-1 text-sm text-muted-foreground">
                    <LuX className="size-4 text-danger" />
                    <div>
                      {t("streaming.restreaming.disabled", {
                        ns: "components/dialog",
                      })}
                    </div>
                    <Popover>
                      <PopoverTrigger asChild>
                        <div className="cursor-pointer p-0">
                          <LuInfo className="size-4" />
                          <span className="sr-only">
                            {t("button.info", { ns: "common" })}
                          </span>
                        </div>
                      </PopoverTrigger>
                      <PopoverContent className="w-80 text-xs">
                        {t("streaming.restreaming.desc.title", {
                          ns: "components/dialog",
                        })}
                        <div className="mt-2 flex items-center text-primary">
                          <Link
                            to={getLocaleDocUrl("configuration/live")}
                            target="_blank"
                            rel="noopener noreferrer"
                            className="inline"
                          >
                            {t("readTheDocumentation", { ns: "common" })}
                            <LuExternalLink className="ml-2 inline-flex size-3" />
                          </Link>
                        </div>
                      </PopoverContent>
                    </Popover>
                  </div>
                </div>
              )}
              {isRestreamed &&
                Object.values(camera.live.streams).length > 0 && (
                  <div className="mt-1 p-2">
                    <div className="mb-1 text-sm">{t("stream.title")}</div>
                    <LiveStreamSelect
                      streams={camera.live.streams}
                      pinnedStream={pinnedStream}
                      playingStream={playingStream}
                      autoAvailable={autoAvailable}
                      autoReason={autoReason}
                      onSelect={onSelectStream}
                      onRetry={onResetStream}
                      disabled={debug || forceLowBandwidth}
                      variant="grid"
                    />

                    {debug && (
                      <div className="flex flex-row items-center gap-1 text-sm text-muted-foreground">
                        <>
                          <LuX className="size-8 text-danger" />
                          <div>{t("stream.debug.picker")}</div>
                        </>
                      </div>
                    )}

                    {preferredLiveMode != "jsmpeg" &&
                      !debug &&
                      isRestreamed && (
                        <div className="mt-1 flex flex-row items-center gap-1 text-sm text-muted-foreground">
                          {streamMetadataLoading ? (
                            <>
                              <ActivityIndicator className="size-4" size={14} />
                              <div>{t("stream.metadata.loading")}</div>
                            </>
                          ) : supportsAudioOutput ? (
                            <>
                              <LuCheck className="size-4 text-success" />
                              <div>{t("stream.audio.available")}</div>
                            </>
                          ) : (
                            <>
                              <LuX className="size-4 text-danger" />
                              <div>{t("stream.audio.unavailable")}</div>
                              <Popover>
                                <PopoverTrigger asChild>
                                  <div className="cursor-pointer p-0">
                                    <LuInfo className="size-4" />
                                    <span className="sr-only">
                                      {t("button.info", { ns: "common" })}
                                    </span>
                                  </div>
                                </PopoverTrigger>
                                <PopoverContent className="w-52 text-xs">
                                  {t("stream.audio.tips.title")}
                                  <div className="mt-2 flex items-center text-primary">
                                    <Link
                                      to={getLocaleDocUrl("configuration/live")}
                                      target="_blank"
                                      rel="noopener noreferrer"
                                      className="inline"
                                    >
                                      {t("readTheDocumentation", {
                                        ns: "common",
                                      })}
                                      <LuExternalLink className="ml-2 inline-flex size-3" />
                                    </Link>
                                  </div>
                                </PopoverContent>
                              </Popover>
                            </>
                          )}
                          {isAdmin && (
                            <Button
                              className="ml-2"
                              size="xs"
                              onClick={onCheckSound}
                            >
                              {t("sound.start", { ns: "components/camera" })}
                            </Button>
                          )}
                        </div>
                      )}
                    {preferredLiveMode != "jsmpeg" &&
                      !debug &&
                      isRestreamed &&
                      supportsAudioOutput && (
                        <div className="flex flex-row items-center gap-1 text-sm text-muted-foreground">
                          {supports2WayTalk ? (
                            <>
                              <LuCheck className="size-4 text-success" />
                              <div>{t("stream.twoWayTalk.available")}</div>
                            </>
                          ) : (
                            <>
                              <LuX className="size-4 text-danger" />
                              <div>{t("stream.twoWayTalk.unavailable")}</div>
                              <Popover>
                                <PopoverTrigger asChild>
                                  <div className="cursor-pointer p-0">
                                    <LuInfo className="size-4" />
                                    <span className="sr-only">
                                      {t("button.info", { ns: "common" })}
                                    </span>
                                  </div>
                                </PopoverTrigger>
                                <PopoverContent className="w-52 text-xs">
                                  {t("stream.twoWayTalk.tips")}
                                  <div className="mt-2 flex items-center text-primary">
                                    <Link
                                      to={getLocaleDocUrl(
                                        "configuration/live/#webrtc-extra-configuration",
                                      )}
                                      target="_blank"
                                      rel="noopener noreferrer"
                                      className="inline"
                                    >
                                      {t("readTheDocumentation", {
                                        ns: "common",
                                      })}
                                      <LuExternalLink className="ml-2 inline-flex size-3" />
                                    </Link>
                                  </div>
                                </PopoverContent>
                              </Popover>
                            </>
                          )}
                        </div>
                      )}
                    {preferredLiveMode == "jsmpeg" &&
                      userPreferredLiveMode != "jsmpeg" &&
                      !forceLowBandwidth &&
                      isRestreamed && (
                        <div className="mt-2 flex flex-col items-center gap-3">
                          <div className="flex flex-row items-center gap-2">
                            <IoIosWarning className="mr-1 size-8 text-danger" />
                            <p className="text-sm">
                              {t(
                                isUnplayable
                                  ? "stream.unplayable.tips"
                                  : "stream.lowBandwidth.tips",
                              )}
                            </p>
                          </div>
                          <Button
                            className={`flex items-center gap-2.5 rounded-lg`}
                            aria-label={t("stream.lowBandwidth.resetStream")}
                            variant="outline"
                            size="sm"
                            disabled={debug}
                            onClick={onResetStream}
                          >
                            <MdOutlineRestartAlt className="size-5 text-primary-variant" />
                            <div className="text-primary-variant">
                              {t("stream.lowBandwidth.resetStream")}
                            </div>
                          </Button>
                        </div>
                      )}
                  </div>
                )}
              {isRestreamed &&
                Object.values(camera.live.streams).length > 0 && (
                  <div className="px-2">
                    <div className="mb-1 text-sm">{t("stream.mode")}</div>
                    <StreamTechnologySelect
                      value={userPreferredLiveMode}
                      onValueChange={setUserPreferredLiveMode}
                      isWebRTCAvailable={isWebRTCAvailable}
                      webRTCUnavailableReason={webRTCUnavailableReason}
                      disabled={debug || forceLowBandwidth}
                    />
                    <p className="mt-1 text-sm text-muted-foreground">
                      {t("stream.technology.description")}
                    </p>
                  </div>
                )}
            </div>
            {isAdmin && (
              <>
                <FilterSwitch
                  label={t("cameraSettings.camera")}
                  isChecked={enabledState == "ON"}
                  onCheckedChange={() =>
                    sendEnabled(enabledState == "ON" ? "OFF" : "ON")
                  }
                />
                <FilterSwitch
                  label={t("cameraSettings.objectDetection")}
                  isChecked={detectState == "ON"}
                  onCheckedChange={() =>
                    sendDetect(detectState == "ON" ? "OFF" : "ON")
                  }
                />
                {recordingEnabled && (
                  <FilterSwitch
                    label={t("cameraSettings.recording")}
                    isChecked={recordState == "ON"}
                    onCheckedChange={() =>
                      sendRecord(recordState == "ON" ? "OFF" : "ON")
                    }
                  />
                )}
                <FilterSwitch
                  label={t("cameraSettings.snapshots")}
                  isChecked={snapshotState == "ON"}
                  onCheckedChange={() =>
                    sendSnapshot(snapshotState == "ON" ? "OFF" : "ON")
                  }
                />
                {audioDetectEnabled && (
                  <FilterSwitch
                    label={t("cameraSettings.audioDetection")}
                    isChecked={audioState == "ON"}
                    onCheckedChange={() =>
                      sendAudio(audioState == "ON" ? "OFF" : "ON")
                    }
                  />
                )}
                {audioDetectEnabled && transcriptionEnabled && (
                  <FilterSwitch
                    label={t("cameraSettings.transcription")}
                    disabled={audioState == "OFF"}
                    isChecked={transcriptionState == "ON"}
                    onCheckedChange={() =>
                      sendTranscription(
                        transcriptionState == "ON" ? "OFF" : "ON",
                      )
                    }
                  />
                )}
                {autotrackingEnabled && (
                  <FilterSwitch
                    label={t("cameraSettings.autotracking")}
                    isChecked={autotrackingState == "ON"}
                    onCheckedChange={() =>
                      sendAutotracking(autotrackingState == "ON" ? "OFF" : "ON")
                    }
                  />
                )}
              </>
            )}

            <div className="mt-3 flex flex-col gap-5">
              {isRestreamed &&
                Object.values(camera.live.streams).length > 0 && (
                  <div className="flex flex-col gap-2">
                    <FilterSwitch
                      label={t("stream.lowBandwidth.force.label")}
                      isChecked={forceLowBandwidth}
                      onCheckedChange={(checked) =>
                        setForceLowBandwidth(checked)
                      }
                      disabled={debug}
                    />
                    <p className="mx-2 -mt-2 text-sm text-muted-foreground">
                      {t("stream.lowBandwidth.force.desc")}
                    </p>
                  </div>
                )}
              <div className="flex flex-col gap-1 px-2">
                <div className="mb-1 text-sm font-medium leading-none">
                  {t("manualRecording.title")}
                </div>
                <div className="flex flex-row items-stretch gap-2">
                  <Button
                    onClick={handleSnapshotClick}
                    disabled={!cameraEnabled || debug || isSnapshotLoading}
                    className="h-auto w-full whitespace-normal"
                  >
                    {isSnapshotLoading && (
                      <ActivityIndicator className="mr-2 size-4" />
                    )}
                    {t("snapshot.takeSnapshot")}
                  </Button>
                  <Button
                    onClick={handleEventButtonClick}
                    className={cn(
                      "h-auto w-full whitespace-normal",
                      isRecording &&
                        "animate-pulse bg-red-500 hover:bg-red-600",
                    )}
                    disabled={debug}
                  >
                    {t("manualRecording." + (isRecording ? "end" : "start"))}
                  </Button>
                </div>
                <p className="text-sm text-muted-foreground">
                  {t("manualRecording.tips")}
                </p>
              </div>
              {isRestreamed && (
                <>
                  <div className="flex flex-col gap-2">
                    <FilterSwitch
                      label={t("manualRecording.playInBackground.label")}
                      isChecked={playInBackground}
                      onCheckedChange={(checked) => {
                        setPlayInBackground(checked);
                      }}
                      disabled={debug}
                    />
                    <p className="mx-2 -mt-2 text-sm text-muted-foreground">
                      {t("manualRecording.playInBackground.desc")}
                    </p>
                  </div>
                  <div className="flex flex-col gap-2">
                    <FilterSwitch
                      label={t("manualRecording.showStats.label")}
                      isChecked={showStats}
                      onCheckedChange={(checked) => {
                        setShowStats(checked);
                      }}
                      disabled={debug}
                    />
                    <p className="mx-2 -mt-2 text-sm text-muted-foreground">
                      {t("manualRecording.showStats.desc")}
                    </p>
                  </div>
                </>
              )}
              <div className="mb-3 flex flex-col">
                <FilterSwitch
                  label={t("streaming.debugView", { ns: "components/dialog" })}
                  isChecked={debug}
                  onCheckedChange={(checked) => setDebug(checked)}
                />
              </div>
            </div>
          </>
        </div>
      </DrawerContent>
    </Drawer>
  );
}
