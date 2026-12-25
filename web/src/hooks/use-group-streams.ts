import { useCallback, useEffect, useMemo, useRef } from "react";
import { useStreamingSettings } from "@/context/streaming-settings-provider";
import useCameraLiveMode from "@/hooks/use-camera-live-mode";
import { useUserPersistence } from "@/hooks/use-user-persistence";
import { CameraConfig, StreamType } from "@/types/frigateConfig";
import { LivePlayerError, LivePlayerMode } from "@/types/live";

/**
 * After this time a camera gets another chance to play the best way it can, in
 * milliseconds. The time doubles as long as that fails.
 */
const RETRY_TIME = 60_000;
const MAX_RETRY_TIME = 3_600_000;

/** How to play a camera. */
export type CameraStream = {
  name: string;
  mode: LivePlayerMode;
  type: StreamType;
  /** For devices that show wrong colors otherwise. */
  useWebGL: boolean;
};

/** The next chance of a camera that couldn't be played. */
type Retry = {
  failedAt: number;
  delay: number;
  timer: ReturnType<typeof setTimeout>;
};

/**
 * Tells how to play the cameras of a group, as somebody has set it up for this device
 * on the Live page.
 */
export function useGroupStreams(
  cameras: CameraConfig[],
  cameraGroup: string,
  isVisible: boolean,
) {
  const { allGroupsStreamingSettings } = useStreamingSettings();
  const [isAutoLive] = useUserPersistence("autoLiveView", true);
  const settings = allGroupsStreamingSettings[cameraGroup];

  const names = useMemo(
    () =>
      Object.fromEntries(
        cameras.map(({ name, live }) => {
          const streams = Object.values(live.streams ?? {});
          const chosen = settings?.[name]?.streamName;
          return [
            name,
            chosen && streams.includes(chosen) ? chosen : (streams[0] ?? ""),
          ];
        }),
      ),
    [cameras, settings],
  );
  const modes = useMemo(
    () =>
      Object.fromEntries(
        cameras.map(({ name }) => [name, settings?.[name]?.playerMode]),
      ),
    [cameras, settings],
  );
  const {
    preferredLiveModes,
    setPreferredLiveModes,
    resetPreferredLiveMode,
    webRTCUsableStates,
  } = useCameraLiveMode(cameras, isVisible, names, modes);

  const streams = useMemo(
    () =>
      Object.fromEntries(
        cameras.map(({ name }): [string, CameraStream] => [
          name,
          {
            name: names[name],
            mode: preferredLiveModes[name] ?? "mse",
            type:
              settings?.[name]?.streamType ??
              (isAutoLive === false ? "no-streaming" : "smart"),
            useWebGL: settings?.[name]?.compatibilityMode ?? false,
          },
        ]),
      ),
    [cameras, names, preferredLiveModes, settings, isAutoLive],
  );

  // it may only have been the network, and nobody reloads a screen at the wall

  const retries = useRef(new Map<string, Retry>());
  const latestReset = useRef(resetPreferredLiveMode);

  useEffect(() => {
    latestReset.current = resetPreferredLiveMode;
  }, [resetPreferredLiveMode]);

  useEffect(() => {
    const planned = retries.current;
    return () => planned.forEach(({ timer }) => clearTimeout(timer));
  }, []);

  const planRetry = useCallback((camera: string) => {
    const now = performance.now();
    const last = retries.current.get(camera);
    clearTimeout(last?.timer);
    // it has worked for a while if this one comes much later than the last retry
    const delay =
      last && now - last.failedAt < last.delay * 2
        ? Math.min(last.delay * 2, MAX_RETRY_TIME)
        : RETRY_TIME;
    const timer = setTimeout(() => latestReset.current(camera), delay);
    retries.current.set(camera, { failedAt: now, delay, timer });
  }, []);

  /** Try another way to play a camera. */
  const handleError = useCallback(
    (camera: string, error: LivePlayerError) => {
      setPreferredLiveModes((modes) => ({
        ...modes,
        [camera]:
          (error === "mse-decode" || error === "mse-codec") &&
          webRTCUsableStates[camera]
            ? "webrtc"
            : "jsmpeg",
      }));
      planRetry(camera);
    },
    [setPreferredLiveModes, webRTCUsableStates, planRetry],
  );

  return { streams, handleError, reset: resetPreferredLiveMode };
}
