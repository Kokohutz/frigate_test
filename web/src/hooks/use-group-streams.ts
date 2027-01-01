import { useCallback, useMemo, useState } from "react";
import useSWR from "swr";
import { useStreamingSettings } from "@/context/streaming-settings-provider";
import useCameraLiveMode, {
  resolveLiveMode,
} from "@/hooks/use-camera-live-mode";
import { usePlayerRetries } from "@/hooks/use-player-retries";
import { useUserPersistence } from "@/hooks/use-user-persistence";
import {
  CameraConfig,
  FrigateConfig,
  GroupStreamingSettings,
  StreamType,
} from "@/types/frigateConfig";
import { LivePlayerError, LivePlayerMode } from "@/types/live";
import { tileStreamOf } from "@/utils/liveStreams";
import { isRestreamedStream } from "@/utils/liveTranscode";

/** How to play a camera. */
export type CameraStream = {
  name: string;
  mode: LivePlayerMode;
  /**
   * The one with the most detail, for while the camera is shown large. Null if there's
   * no better one, or if it couldn't be played lately.
   */
  sharper: { name: string; mode: LivePlayerMode } | null;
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
  const { data: config } = useSWR<FrigateConfig>("config");
  const { allGroupsStreamingSettings } = useStreamingSettings();
  const [isAutoLive] = useUserPersistence("autoLiveView", true);
  const settings = allGroupsStreamingSettings[cameraGroup];

  const names = useMemo(
    () =>
      Object.fromEntries(
        cameras.map((camera) => [
          camera.name,
          chosenStreamOf(camera, settings) ??
            tileStreamOf(camera, cameras.length),
        ]),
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
  /** The cameras whose best stream couldn't be played lately. */
  const [troubled, setTroubled] = useState<ReadonlySet<string>>(new Set());

  const streams = useMemo(
    () =>
      Object.fromEntries(
        cameras.map((camera): [string, CameraStream] => {
          const { name } = camera;
          const best = Object.values(camera.live.streams)[0];
          const mode = resolveLiveMode(
            isRestreamedStream(config, best),
            "MediaSource" in window || "ManagedMediaSource" in window,
            webRTCUsableStates[name] ?? false,
            modes[name],
          );
          const hasSharper =
            best !== names[name] &&
            mode !== "jsmpeg" &&
            // whoever has chosen a stream wants that one
            !chosenStreamOf(camera, settings) &&
            !troubled.has(name) &&
            !savesData();
          return [
            name,
            {
              name: names[name],
              mode: preferredLiveModes[name] ?? "mse",
              sharper: hasSharper ? { name: best, mode } : null,
              type:
                settings?.[name]?.streamType ??
                (isAutoLive === false ? "no-streaming" : "smart"),
              useWebGL: settings?.[name]?.compatibilityMode ?? false,
            },
          ];
        }),
      ),
    [
      troubled,
      cameras,
      config,
      names,
      modes,
      preferredLiveModes,
      settings,
      isAutoLive,
      webRTCUsableStates,
    ],
  );

  const planRetry = usePlayerRetries(resetPreferredLiveMode);
  const planSharperRetry = usePlayerRetries(
    useCallback(
      (camera) =>
        setTroubled(
          (troubled) =>
            new Set([...troubled].filter((name) => name !== camera)),
        ),
      [],
    ),
  );

  /** Try another way to play a camera. */
  const handleError = useCallback(
    (camera: string, error: LivePlayerError, isSharper = false) => {
      if (isSharper) {
        setTroubled((troubled) => new Set(troubled).add(camera));
      } else {
        setPreferredLiveModes((modes) => ({
          ...modes,
          [camera]:
            (error === "mse-decode" || error === "mse-codec") &&
            webRTCUsableStates[camera]
              ? "webrtc"
              : "jsmpeg",
        }));
      }

      // what the browser can't play, it can't play later either
      if (error !== "mse-codec") {
        (isSharper ? planSharperRetry : planRetry)(camera);
      }
    },
    [setPreferredLiveModes, webRTCUsableStates, planRetry, planSharperRetry],
  );

  return { streams, handleError, reset: resetPreferredLiveMode };
}

/** What somebody has chosen for a camera, undefined if there's no such stream anymore. */
function chosenStreamOf(
  { name, live }: CameraConfig,
  settings: GroupStreamingSettings | undefined,
): string | undefined {
  const chosen = settings?.[name]?.streamName;
  return Object.values(live.streams).find((stream) => stream === chosen);
}

/** Whether somebody has told the browser to be careful with data. */
function savesData(): boolean {
  const { connection } = navigator as Navigator & {
    connection?: { saveData?: boolean };
  };
  return connection?.saveData === true;
}
