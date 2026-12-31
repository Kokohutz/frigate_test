import { useCallback, useMemo } from "react";
import { useStreamingSettings } from "@/context/streaming-settings-provider";
import useCameraLiveMode from "@/hooks/use-camera-live-mode";
import { usePlayerRetries } from "@/hooks/use-player-retries";
import { useUserPersistence } from "@/hooks/use-user-persistence";
import { CameraConfig, StreamType } from "@/types/frigateConfig";
import { LivePlayerError, LivePlayerMode } from "@/types/live";

/** How to play a camera. */
export type CameraStream = {
  name: string;
  mode: LivePlayerMode;
  type: StreamType;
  /** For devices that show wrong colors otherwise. */
  useWebGL: boolean;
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

  const planRetry = usePlayerRetries(resetPreferredLiveMode);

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

      // what the browser can't play, it can't play later either
      if (error !== "mse-codec") {
        planRetry(camera);
      }
    },
    [setPreferredLiveModes, webRTCUsableStates, planRetry],
  );

  return { streams, handleError, reset: resetPreferredLiveMode };
}
