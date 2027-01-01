import { baseUrl } from "@/api/baseUrl";
import { useUnfreezeVideo } from "@/hooks/use-unfreeze-video";
import { useUserPersistence } from "@/hooks/use-user-persistence";
import { liveListening } from "@/lib/sound-recognition/liveListening";
import { LiveSound } from "@/lib/sound-recognition/liveSound";
import {
  LiveHealthSample,
  LivePlayerError,
  PlayerStatsType,
  VideoResolutionType,
} from "@/types/live";
import {
  SetStateAction,
  useCallback,
  useEffect,
  useMemo,
  useRef,
  useState,
} from "react";
import { isIOS, isSafari } from "react-device-detect";

type MSEPlayerProps = {
  camera: string;
  className?: string;
  playbackEnabled?: boolean;
  audioEnabled?: boolean;
  volume?: number;
  playInBackground?: boolean;
  pip?: boolean;
  getStats?: boolean;
  setStats?: (stats: PlayerStatsType) => void;
  onPlaying?: () => void;
  /** Called when the video stops, and is about to come back. */
  onWaiting?: () => void;
  setFullResolution?: React.Dispatch<SetStateAction<VideoResolutionType>>;
  onError?: (error: LivePlayerError) => void;
  onHealthSample?: (sample: LiveHealthSample) => void;
  /** The camera that it shows, if this device may listen to it. */
  soundOf?: string;
};

/** What go2rtc's reply names if there's video in it. */
const VIDEO_CODEC = /avc[13]|hvc1|hev1|av01|vp0?[89]/;

/**
 * How many times longer than in the middle of a video the wait for its start may be.
 * The server only connects to the camera now, which many take seconds for, above all
 * behind a VPN.
 */
const ANSWER_PATIENCE = 2;
/** Milliseconds until something has to arrive. Some cameras send a whole picture rarely. */
const FIRST_DATA_TIME = 15_000;

/**
 * If the video stops, it may only be the network, or a server that starts again. These
 * are the milliseconds between two attempts to connect, and until it has to be back.
 */
const RETRY_INTERVAL = 1000;
const MAX_BREAK = 10_000;
/**
 * The connection is too slow for this video if it stops twice within the first of these
 * times, or gets stuck this soon after its start, in milliseconds.
 */
const STABLE_TIME = 60_000;
const MIN_RUN = 10_000;

/** Much more than the largest picture, and than what comes while one is taken in. */
const MAX_QUEUED_BYTES = 64 * 1024 * 1024;

function join(chunks: Uint8Array<ArrayBuffer>[], length: number) {
  if (chunks.length === 1) {
    return chunks[0];
  }

  const joined: Uint8Array<ArrayBuffer> = new Uint8Array(length);
  let offset = 0;

  for (const chunk of chunks) {
    joined.set(chunk, offset);
    offset += chunk.byteLength;
  }

  return joined;
}

function MSEPlayer({
  camera,
  className,
  playbackEnabled = true,
  audioEnabled = false,
  volume,
  playInBackground = false,
  pip = false,
  getStats = false,
  setStats,
  onPlaying,
  onWaiting,
  setFullResolution,
  onError,
  onHealthSample,
  soundOf,
}: MSEPlayerProps) {
  const BUFFERING_COOLDOWN_TIMEOUT: number = 5000;

  const CODECS: string[] = [
    "avc1.640029", // H.264 high 4.1 (Chromecast 1st and 2nd Gen)
    "avc1.64002A", // H.264 high 4.2 (Chromecast 3rd Gen)
    "avc1.640033", // H.264 high 5.1 (Chromecast with Google TV)
    "hvc1.1.6.L153.B0", // H.265 main 5.1 (Chromecast Ultra)
    "mp4a.40.2", // AAC LC
    "mp4a.40.5", // AAC HE
    "flac", // FLAC (PCM compatible)
    "opus", // OPUS Chrome, Firefox
  ];

  const visibilityCheck: boolean = !pip;
  const [isPlaying, setIsPlaying] = useState(false);
  const lastJumpTimeRef = useRef(0);

  const MAX_BUFFER_ENTRIES = 10; // Size of the rolling window  of buffered times
  const bufferTimes = useRef<number[]>([]);
  const bufferIndex = useRef(0);

  const [errorCount, setErrorCount] = useState<number>(0);
  const totalBytesLoaded = useRef(0);
  const appendingRef = useRef(false);

  const [fallbackTimeout] = useUserPersistence<number>(
    "liveFallbackTimeout",
    3,
  );

  const videoRef = useRef<HTMLVideoElement>(null);
  const wsRef = useRef<WebSocket | null>(null);
  const reconnectTIDRef = useRef<number | null>(null);
  const intentionalDisconnectRef = useRef<boolean>(false);
  const onCloseRef = useRef<(() => void) | null>(null);
  const ondataRef = useRef<((data: ArrayBufferLike) => void) | null>(null);
  const onmessageRef = useRef<{
    [key: string]: (msg: { value: string; type: string }) => void;
  }>({});
  const msRef = useRef<MediaSource | null>(null);
  const mseCodecRef = useRef<string | null>(null);
  const mseTimeoutRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  // a ref, as an older onDisconnect has to stop a newer timeout. Otherwise that
  // one ends the next connection, if it hasn't got any data until then
  const bufferTimeoutRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  /** Runs while the video has stopped and may still come back. */
  const breakTimeoutRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  const lastBreakRef = useRef(-Infinity);
  /** When the first picture of this connection was there. */
  const startedAtRef = useRef(Infinity);
  const mseResponseReceivedRef = useRef<boolean>(false);

  const wsURL = useMemo(() => {
    return `${baseUrl.replace(/^http/, "ws")}live/mse/api/ws?src=${camera}`;
  }, [camera]);

  // socket handlers are bound once per connection, so they reach the
  // current onError through a ref
  const onErrorRef = useRef(onError);
  const onWaitingRef = useRef(onWaiting);
  const soundOfRef = useRef(soundOf);
  useEffect(() => {
    onErrorRef.current = onError;
    onWaitingRef.current = onWaiting;
    soundOfRef.current = soundOf;
  }, [onError, onWaiting, soundOf]);

  const handleError = useCallback(
    (error: LivePlayerError, description: string = "Unknown error") => {
      // eslint-disable-next-line no-console
      console.error(
        `${camera} - MSE error '${error}': ${description} See the documentation: https://docs.frigate.video/configuration/live/#live-player-error-messages`,
      );

      if (mseCodecRef.current) {
        // eslint-disable-next-line no-console
        console.error(
          `${camera} - Browser negotiated codecs: ${mseCodecRef.current}`,
        );
        // eslint-disable-next-line no-console
        console.error(`${camera} - Supported codecs: ${CODECS.join(", ")}`);
      }
      onErrorRef.current?.(error);
    },
    // we know that these deps are correct
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [camera],
  );

  const handleLoadedMetadata = useCallback(() => {
    if (videoRef.current && setFullResolution) {
      setFullResolution({
        width: videoRef.current.videoWidth,
        height: videoRef.current.videoHeight,
      });
    }
  }, [setFullResolution]);

  const play = () => {
    const currentVideo = videoRef.current;

    if (currentVideo) {
      currentVideo.play().catch((er: { name: string }) => {
        if (er.name === "NotAllowedError" && !currentVideo.muted) {
          currentVideo.muted = true;
          currentVideo.play().catch(() => {});
        }
      });
    }
  };

  const send = useCallback(
    (value: object) => {
      if (wsRef.current) wsRef.current.send(JSON.stringify(value));
    },
    [wsRef],
  );

  const codecs = useCallback((isSupported: (type: string) => boolean) => {
    return CODECS.filter((codec) =>
      isSupported(`video/mp4; codecs="${codec}"`),
    ).join();

    // we know that these deps are correct
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const onConnect = useCallback(() => {
    if (!videoRef.current?.isConnected || !wsURL || wsRef.current) {
      return false;
    }

    intentionalDisconnectRef.current = false;
    wsRef.current = new WebSocket(wsURL);
    wsRef.current.binaryType = "arraybuffer";
    wsRef.current.addEventListener("open", onOpen);
    // Capture current onClose identity so removeEventListener can find it later
    onCloseRef.current = onClose;
    wsRef.current.addEventListener("close", onClose);
    // we know that these deps are correct
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [wsURL]);

  const closeConnection = useCallback(() => {
    if (bufferTimeoutRef.current !== null) {
      clearTimeout(bufferTimeoutRef.current);
      bufferTimeoutRef.current = null;
    }

    // Clear any pending MSE timeout
    if (mseTimeoutRef.current !== null) {
      clearTimeout(mseTimeoutRef.current);
      mseTimeoutRef.current = null;
    }

    // Clear any pending reconnect attempts
    if (reconnectTIDRef.current !== null) {
      clearTimeout(reconnectTIDRef.current);
      reconnectTIDRef.current = null;
    }

    setIsPlaying(false);

    if (wsRef.current) {
      const ws = wsRef.current;
      wsRef.current = null;
      const currentReadyState = ws.readyState;

      intentionalDisconnectRef.current = true;

      // Remove event listeners to prevent them firing during close.
      // Use onCloseRef to remove the exact function that was attached in onConnect,
      // since onClose may have been recreated by React since then.
      try {
        ws.removeEventListener("open", onOpen);
        if (onCloseRef.current) {
          ws.removeEventListener("close", onCloseRef.current);
          onCloseRef.current = null;
        }
      } catch {
        // Ignore errors removing listeners
      }

      // Close the socket in any non-CLOSED state, including CONNECTING.
      // A CONNECTING socket that is not closed will complete its handshake
      // and remain open, leaking a browser connection.
      if (currentReadyState !== WebSocket.CLOSED) {
        try {
          ws.close();
        } catch {
          // Ignore close errors
        }
      }
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const endBreak = useCallback(() => {
    if (breakTimeoutRef.current !== null) {
      clearTimeout(breakTimeoutRef.current);
      breakTimeoutRef.current = null;
    }
  }, []);

  const onDisconnect = useCallback(() => {
    endBreak();
    closeConnection();
  }, [endBreak, closeConnection]);

  /** The video has stopped, so connect again, or let it be played another way. */
  const recover = useCallback((reason: string, isTooSlow = false) => {
    closeConnection();

    if (breakTimeoutRef.current !== null) {
      reconnect(RETRY_INTERVAL);
      return;
    }

    const now = Date.now();
    const isTooOften = now - lastBreakRef.current < STABLE_TIME;
    lastBreakRef.current = now;

    if ((isTooSlow || isTooOften) && onErrorRef.current) {
      handleError("stalled", reason);
      return;
    }

    breakTimeoutRef.current = setTimeout(() => {
      // it goes on trying if there's no other way to play it
      if (onErrorRef.current) {
        onDisconnect();
        handleError("stalled", reason);
      }
    }, MAX_BREAK);
    onWaitingRef.current?.();
    onConnect();
    // reconnect is defined below, and all others are stable
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const handlePause = useCallback(() => {
    // don't let the user pause the live stream
    if (isPlaying && playbackEnabled) {
      videoRef.current?.play();
    }
  }, [isPlaying, playbackEnabled]);

  const onOpen = useCallback(() => {
    // If we were marked for intentional disconnect while connecting, close immediately
    if (intentionalDisconnectRef.current) {
      wsRef.current?.close();
      wsRef.current = null;
      return;
    }

    wsRef.current?.addEventListener("message", (ev) => {
      if (typeof ev.data === "string") {
        const msg = JSON.parse(ev.data);
        for (const mode in onmessageRef.current) {
          onmessageRef.current[mode](msg);
        }
      } else {
        ondataRef.current?.(ev.data);
      }
    });

    ondataRef.current = null;
    onmessageRef.current = {};

    // Reset the MSE response flag for this new connection
    mseResponseReceivedRef.current = false;

    // Create a fresh MediaSource for this connection to avoid stale sourceopen events
    // from previous connections interfering with this one
    const MediaSourceConstructor =
      "ManagedMediaSource" in window ? window.ManagedMediaSource : MediaSource;
    // @ts-expect-error for typing
    msRef.current = new MediaSourceConstructor();

    onMse();
    // onMse is defined below and stable
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const reconnect = (delay: number) => {
    reconnectTIDRef.current = window.setTimeout(() => {
      reconnectTIDRef.current = null;
      onConnect();
    }, delay);
  };

  // nobody hears of a connection that this player closes itself
  const onClose = useCallback(
    () => recover("The connection was closed."),
    [recover],
  );

  const sendWithTimeout = (value: object, timeout: number) => {
    return new Promise<void>((resolve, reject) => {
      // Don't start timeout if WS isn't connected - this can happen when
      // sourceopen fires from a previous connection after we've already disconnected
      if (!wsRef.current || wsRef.current.readyState !== WebSocket.OPEN) {
        // Reject so caller knows this didn't work
        reject(new Error("WebSocket not connected"));
        return;
      }

      // If we've already received an MSE response for this connection, don't start another timeout
      if (mseResponseReceivedRef.current) {
        resolve();
        return;
      }

      // Clear any existing MSE timeout from a previous attempt
      if (mseTimeoutRef.current !== null) {
        clearTimeout(mseTimeoutRef.current);
        mseTimeoutRef.current = null;
      }

      const timeoutId = setTimeout(() => {
        // Only reject if we haven't received a response yet
        if (!mseResponseReceivedRef.current) {
          mseTimeoutRef.current = null;
          reject(new Error("Timeout waiting for response"));
        }
      }, timeout);

      mseTimeoutRef.current = timeoutId;

      // Override the onmessageRef handler for mse type to resolve the promise on response
      const originalHandler = onmessageRef.current["mse"];
      onmessageRef.current["mse"] = (msg) => {
        if (msg.type === "mse") {
          // Mark that we've received the response
          mseResponseReceivedRef.current = true;

          // Clear the timeout (use ref to clear the current one, not closure)
          if (mseTimeoutRef.current !== null) {
            clearTimeout(mseTimeoutRef.current);
            mseTimeoutRef.current = null;
          }

          // Call original handler in try-catch so errors don't prevent promise resolution
          if (originalHandler) {
            try {
              originalHandler(msg);
            } catch {
              // Don't reject - we got the response, just let the error bubble
            }
          }

          resolve();
        }
      };

      send(value);
    });
  };

  const onMse = () => {
    if ("ManagedMediaSource" in window) {
      // safari
      const MediaSource = window.ManagedMediaSource;

      msRef.current?.addEventListener(
        "sourceopen",
        () => {
          sendWithTimeout(
            {
              type: "mse",
              // @ts-expect-error for typing
              value: codecs(MediaSource.isTypeSupported),
            },
            (fallbackTimeout ?? 3) * ANSWER_PATIENCE * 1000,
          ).catch(() => {
            if (wsRef.current) {
              onDisconnect();
            }
            if (isIOS || isSafari) {
              handleError("mse-decode", "Safari cannot open MediaSource.");
            } else {
              handleError("startup", "Error opening MediaSource.");
            }
          });
        },
        { once: true },
      );

      if (videoRef.current) {
        videoRef.current.disableRemotePlayback = true;
        videoRef.current.srcObject = msRef.current;
      }
    } else {
      // non safari
      msRef.current?.addEventListener(
        "sourceopen",
        () => {
          URL.revokeObjectURL(videoRef.current?.src || "");
          sendWithTimeout(
            {
              type: "mse",
              value: codecs(MediaSource.isTypeSupported),
            },
            (fallbackTimeout ?? 3) * ANSWER_PATIENCE * 1000,
          ).catch(() => {
            // Only report errors if we actually had a connection that failed
            // If WS wasn't connected, this is a stale sourceopen event from a previous connection
            if (wsRef.current) {
              onDisconnect();
              if (isIOS || isSafari) {
                handleError("mse-decode", "Safari cannot open MediaSource.");
              } else {
                handleError("startup", "Error opening MediaSource.");
              }
            }
          });
        },
        { once: true },
      );
      if (videoRef.current && msRef.current) {
        videoRef.current.src = URL.createObjectURL(msRef.current);
        videoRef.current.srcObject = null;
      }
    }
    play();

    onmessageRef.current["mse"] = (msg) => {
      if (msg.type !== "mse") return;

      // Store the codec value for error logging
      mseCodecRef.current = msg.value;

      // with nothing but sound, the picture would stay black for good
      if (!VIDEO_CODEC.test(msg.value)) {
        if (wsRef.current) {
          onDisconnect();
        }
        handleError("mse-codec", "This browser can only play the sound.");
        return;
      }

      // otherwise, nothing would tell if there never comes any video
      const { current: bytesBefore } = totalBytesLoaded;
      mseTimeoutRef.current = setTimeout(() => {
        mseTimeoutRef.current = null;

        if (wsRef.current && totalBytesLoaded.current === bytesBefore) {
          onDisconnect();
          handleError("stalled", "The camera doesn't send any video.");
        }
      }, FIRST_DATA_TIME);

      let sb: SourceBuffer | undefined;
      try {
        sb = msRef.current?.addSourceBuffer(msg.value);
        if (sb?.mode) {
          sb.mode = "segments";
        }
      } catch (e) {
        // Safari sometimes throws this error
        if (e instanceof DOMException && e.name === "InvalidStateError") {
          if (wsRef.current) {
            onDisconnect();
          }
          handleError("mse-decode", "Safari reported InvalidStateError.");
          return;
        } else {
          throw e; // Re-throw if it's not the error we're handling
        }
      }

      // a single picture of a 4K stream can have several megabytes, and leaving out
      // any of it would break everything that follows
      let queue: Uint8Array<ArrayBuffer>[] = [];
      let queuedBytes = 0;

      const removeUntil = (end: number) => {
        const { buffered } = sb!;

        if (buffered.length === 0 || end - buffered.start(0) <= 1) {
          return false;
        }

        sb!.remove(buffered.start(0), end);
        return true;
      };

      const appendQueue = () => {
        if (!sb || sb.updating || queue.length === 0) {
          return;
        }

        const chunk = join(queue, queuedBytes);
        queue = [chunk];

        try {
          sb.appendBuffer(chunk);
          queue = [];
          queuedBytes = 0;
        } catch (e) {
          const isFull = (e as DOMException).name === "QuotaExceededError";

          // it goes on once there's room, unless the player is closed anyway
          if (!isFull) {
            queue = [];
            queuedBytes = 0;
          } else if (
            !removeUntil((videoRef.current?.currentTime ?? 0) - 1) &&
            wsRef.current
          ) {
            onDisconnect();
            handleError("stalled", "The browser has no room for more video.");
          }
        }
      };

      sb?.addEventListener("updateend", () => {
        if (sb.updating) return;

        try {
          const { buffered } = sb;
          const end = buffered.length
            ? buffered.end(buffered.length - 1) - 15
            : 0;

          // a stream that always has more to add needs that as well
          if (queue.length > 0 && !(end > 0 && removeUntil(end - 15))) {
            appendQueue();
            return;
          }

          if (queue.length > 0) {
            return;
          }

          appendingRef.current = false;

          if (removeUntil(end)) {
            msRef.current?.setLiveSeekableRange(end, end + 15);
          }
        } catch {
          // no-op
        }
      });

      const sound = new LiveSound();

      ondataRef.current = (data) => {
        totalBytesLoaded.current += data.byteLength;
        appendingRef.current = true;
        queue.push(new Uint8Array<ArrayBuffer>(data as ArrayBuffer));
        queuedBytes += data.byteLength;

        if (queuedBytes > MAX_QUEUED_BYTES && wsRef.current) {
          onDisconnect();
          handleError("stalled", "The video comes faster than it's taken in.");
          return;
        }

        appendQueue();
        sound.take(data as ArrayBuffer);

        if (soundOfRef.current) {
          liveListening.note(soundOfRef.current, sound);
        }
      };
    };

    // go2rtc answers a codec it cannot provide with an error message
    // instead of a negotiation reply
    onmessageRef.current["error"] = (msg) => {
      if (msg.type !== "error" || !msg.value?.includes("codecs not matched")) {
        return;
      }

      if (wsRef.current) {
        onDisconnect();
      }
      handleError("mse-codec", msg.value);
    };
  };

  const getBufferedTime = (video: HTMLVideoElement | null) => {
    if (!video || video.buffered.length === 0) return 0;
    return video.buffered.end(video.buffered.length - 1) - video.currentTime;
  };

  const jumpToLive = () => {
    if (!videoRef.current) return;

    const buffered = videoRef.current.buffered;
    if (buffered.length > 0) {
      const liveEdge = buffered.end(buffered.length - 1);
      // Jump to the live edge
      videoRef.current.currentTime = liveEdge - 0.75;
      lastJumpTimeRef.current = Date.now();
    }
  };

  const calculateAdaptiveBufferThreshold = () => {
    const filledEntries = bufferTimes.current.length;
    const sum = bufferTimes.current.reduce((a, b) => a + b, 0);
    const averageBufferTime = filledEntries ? sum / filledEntries : 0;
    return averageBufferTime * (isSafari || isIOS ? 3 : 1.5);
  };

  const calculateAdaptivePlaybackRate = (
    bufferTime: number,
    bufferThreshold: number,
  ) => {
    const alpha = 0.2; // aggressiveness of playback rate increase
    const beta = 0.5; // steepness of exponential growth

    // don't adjust playback rate if we're close enough to live
    // or if we just started streaming
    if (
      ((bufferTime <= bufferThreshold && bufferThreshold < 3) ||
        bufferTime < 3) &&
      bufferTimes.current.length <= MAX_BUFFER_ENTRIES
    ) {
      return 1;
    }
    const rate = 1 + alpha * Math.exp(beta * bufferTime - bufferThreshold);
    return Math.min(rate, 2);
  };

  const onProgress = useCallback(() => {
    const bufferTime = getBufferedTime(videoRef.current);

    if (
      videoRef.current &&
      (videoRef.current.playbackRate === 1 || bufferTime < 3)
    ) {
      if (bufferTimes.current.length < MAX_BUFFER_ENTRIES) {
        bufferTimes.current.push(bufferTime);
      } else {
        bufferTimes.current[bufferIndex.current] = bufferTime;
        bufferIndex.current = (bufferIndex.current + 1) % MAX_BUFFER_ENTRIES;
      }
    }

    const bufferThreshold = calculateAdaptiveBufferThreshold();

    // if we have > 3 seconds of buffered data and we're still not playing,
    // something might be wrong - maybe codec issue, no audio, etc
    // so mark the player as playing so that error handlers will fire
    if (!isPlaying && playbackEnabled && bufferTime > 3) {
      setIsPlaying(true);
      lastJumpTimeRef.current = Date.now();

      // without a picture, that would only show a black one
      if (
        videoRef.current &&
        videoRef.current.readyState >= HTMLMediaElement.HAVE_CURRENT_DATA
      ) {
        onPlaying?.();
      }
    }

    // if we have more than 10 seconds of buffer, something's wrong so error out
    if (
      isPlaying &&
      playbackEnabled &&
      (bufferThreshold > 10 || bufferTime > 10)
    ) {
      onDisconnect();
      handleError(
        "stalled",
        "Buffer time (10 seconds) exceeded, browser may not be playing media correctly.",
      );
    }

    const playbackRate = calculateAdaptivePlaybackRate(
      bufferTime,
      bufferThreshold,
    );

    // if we're above our rolling average threshold or have > 3 seconds of
    // buffered data and we're playing, we may have drifted from actual live
    // time
    if (videoRef.current && isPlaying && playbackEnabled) {
      if (
        (isSafari || isIOS) &&
        bufferTime > 3 &&
        Date.now() - lastJumpTimeRef.current > BUFFERING_COOLDOWN_TIMEOUT
      ) {
        // Jump to live on Safari/iOS due to a change of playback rate causing re-buffering
        jumpToLive();
      } else {
        // increase/decrease playback rate to compensate - non Safari/iOS only
        if (videoRef.current.playbackRate !== playbackRate) {
          videoRef.current.playbackRate = playbackRate;
        }
      }
    }

    if (onError != undefined) {
      if (videoRef.current?.paused) {
        return;
      }

      if (bufferTimeoutRef.current !== null) {
        clearTimeout(bufferTimeoutRef.current);
      }

      const timeoutDuration =
        bufferTime == 0
          ? (fallbackTimeout ?? 3) * 2 * 1000
          : (fallbackTimeout ?? 3) * 1000;
      bufferTimeoutRef.current = setTimeout(() => {
        if (
          document.visibilityState === "visible" &&
          wsRef.current != null &&
          videoRef.current
        ) {
          recover(
            `Media playback has stalled after ${timeoutDuration / 1000} seconds due to insufficient buffering or a network interruption.`,
            Date.now() - startedAtRef.current < MIN_RUN,
          );
        }
      }, timeoutDuration);
    }
  }, [
    isPlaying,
    onDisconnect,
    recover,
    handleError,
    onError,
    onPlaying,
    playbackEnabled,
    fallbackTimeout,
  ]);

  useEffect(() => {
    if (!playbackEnabled) {
      return;
    }

    onConnect();

    return () => {
      onDisconnect();
    };
    // we know that these deps are correct
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [playbackEnabled]);

  useUnfreezeVideo(videoRef, playbackEnabled);

  // check visibility

  useEffect(() => {
    if (!playbackEnabled || !visibilityCheck) {
      return;
    }

    if (!("hidden" in document)) {
      return;
    }

    const listener = () => {
      if (document.hidden) {
        onDisconnect();
      } else if (videoRef.current?.isConnected) {
        onConnect();
      }
    };

    if (!playInBackground) {
      document.addEventListener("visibilitychange", listener);
    }

    return () => {
      if (!playInBackground) {
        document.removeEventListener("visibilitychange", listener);
      }
    };
  }, [
    playbackEnabled,
    visibilityCheck,
    playInBackground,
    onConnect,
    onDisconnect,
  ]);

  // control pip

  useEffect(() => {
    if (!videoRef.current || !pip) {
      return;
    }

    videoRef.current.requestPictureInPicture();
  }, [pip, videoRef]);

  // control volume

  useEffect(() => {
    if (!videoRef.current || volume == undefined) {
      return;
    }

    videoRef.current.volume = volume;
  }, [volume, videoRef]);

  // stats and health samples

  const onHealthSampleRef = useRef(onHealthSample);
  useEffect(() => {
    onHealthSampleRef.current = onHealthSample;
  }, [onHealthSample]);
  const sampleHealth = onHealthSample !== undefined;

  useEffect(() => {
    const video = videoRef.current;
    let lastLoadedBytes = totalBytesLoaded.current;
    let lastTimestamp = Date.now();
    let healthBytes = lastLoadedBytes;
    let healthTimestamp = lastTimestamp;
    // a restart mid-stream must not count the existing buffer as new media
    let lastBufferedEnd =
      video && video.buffered.length > 0
        ? video.buffered.end(video.buffered.length - 1)
        : 0;
    let deferred = false;

    if (!getStats && !sampleHealth) return;

    const update = () => {
      if (!video) {
        return;
      }

      const now = Date.now();
      const bytesLoaded = totalBytesLoaded.current;

      if (getStats) {
        const timeElapsed = (now - lastTimestamp) / 1000; // seconds
        const bandwidth = (bytesLoaded - lastLoadedBytes) / timeElapsed / 1000; // kBps

        lastLoadedBytes = bytesLoaded;
        lastTimestamp = now;

        const videoQuality = video.getVideoPlaybackQuality();
        const { totalVideoFrames, droppedVideoFrames } = videoQuality;
        const droppedFrameRate = totalVideoFrames
          ? (droppedVideoFrames / totalVideoFrames) * 100
          : 0;

        setStats?.({
          streamType: "MSE",
          bandwidth,
          totalFrames: totalVideoFrames,
          droppedFrames: droppedVideoFrames || undefined,
          decodedFrames: totalVideoFrames - droppedVideoFrames,
          droppedFrameRate,
        });
      }

      if (!sampleHealth) {
        return;
      }

      // a sample taken mid-append would count the bytes without their
      // media, so it waits one tick for the append to land
      if (appendingRef.current && !deferred) {
        deferred = true;
        return;
      }
      deferred = false;

      // the buffered end tracks delivered media, so playback-rate
      // catch-up does not skew it
      const bufferedEnd =
        video.buffered.length > 0
          ? video.buffered.end(video.buffered.length - 1)
          : 0;
      const mediaSeconds = bufferedEnd - lastBufferedEnd;
      const bytes = bytesLoaded - healthBytes;
      const wallSeconds = (now - healthTimestamp) / 1000;

      lastBufferedEnd = bufferedEnd;
      healthBytes = bytesLoaded;
      healthTimestamp = now;

      // a reconnect starts a new MediaSource timeline
      if (mediaSeconds < 0) {
        return;
      }

      if (
        document.visibilityState !== "visible" ||
        (video.paused && bufferedEnd > 0)
      ) {
        return;
      }

      onHealthSampleRef.current?.({ bytes, mediaSeconds, wallSeconds });
    };

    const interval = setInterval(update, 1000);

    return () => {
      clearInterval(interval);
      if (getStats) {
        setStats?.({
          streamType: "-",
          bandwidth: 0,
          totalFrames: 0,
          droppedFrames: undefined,
          decodedFrames: 0,
          droppedFrameRate: 0,
        });
      }
    };
  }, [setStats, getStats, sampleHealth]);

  return (
    <video
      ref={videoRef}
      className={className}
      playsInline
      preload="auto"
      onLoadedData={() => {
        endBreak();
        startedAtRef.current = Date.now();
        handleLoadedMetadata?.();
        onPlaying?.();
        setIsPlaying(true);
        lastJumpTimeRef.current = Date.now();
      }}
      muted={!audioEnabled}
      onPause={handlePause}
      onProgress={onProgress}
      onError={(e) => {
        if (
          // @ts-expect-error code does exist
          e.target.error.code == MediaError.MEDIA_ERR_NETWORK
        ) {
          if (wsRef.current) {
            onDisconnect();
          }
          handleError("startup", "Browser reported a network error.");
        }

        if (
          // @ts-expect-error code does exist
          e.target.error.code == MediaError.MEDIA_ERR_DECODE &&
          (isSafari || isIOS)
        ) {
          if (wsRef.current) {
            onDisconnect();
          }
          handleError("mse-decode", "Safari reported decoding errors.");
        }

        setErrorCount((prevCount) => prevCount + 1);

        if (wsRef.current) {
          onDisconnect();
          if (errorCount >= 3) {
            // too many mse errors, try jsmpeg
            handleError("startup", `Max error count ${errorCount} exceeded.`);
          } else {
            reconnect(5000);
          }
        }
      }}
    />
  );
}

export default MSEPlayer;
