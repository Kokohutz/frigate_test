import { useCallback, useEffect, useRef, useState } from "react";
import type { TwoWayTalkError } from "@/types/live";
import { useMicrophone } from "./use-microphone";

/** Whoever lets go this soon has tapped the button, and keeps talking until the next tap. */
const TAP_TIME = 300;
/** Milliseconds for which the camera stays ready for the next sentence. */
const PAUSE_TIME = 20_000;

export type Talk = {
  status: "off" | "connecting" | "on";
  /** Whether it ends as soon as the button is let go. */
  isHeld: boolean;
  sound: MediaStream | null;
  press: () => void;
  release: () => void;
  /** Ends it, also if the button was tapped. */
  stop: () => void;
};

type TalkOptions = {
  stream: string;
  isPossible: boolean;
  /** Something else that the camera says. It's only for one at a time. */
  other: { isOn: boolean; stop: () => void };
  onError: (error: TwoWayTalkError) => void;
};

/** Talking through a camera, as long as a button is held or from one tap to the next. */
export function useTalk({
  stream,
  isPossible,
  other: { isOn: isOtherOn, stop: stopOther },
  onError,
}: TalkOptions): Talk {
  const [mode, setMode] = useState<"off" | "held" | "tapped">("off");
  const [isPausing, setIsPausing] = useState(false);
  /** When the button was pressed to begin, null if that press was to end it. */
  const begunAt = useRef<number | null>(null);
  const isTalking = mode !== "off";

  const stop = useCallback(() => {
    begunAt.current = null;
    setMode("off");
  }, []);

  const press = useCallback(() => {
    if (!isPossible) {
      return;
    }

    // whoever wants to talk doesn't have to wait for it
    stopOther();
    begunAt.current = mode === "off" ? performance.now() : null;
    setMode(mode === "off" ? "held" : "off");
    setIsPausing(true);
  }, [isPossible, mode, stopOther]);

  const release = useCallback(() => {
    if (begunAt.current !== null) {
      const isTap = performance.now() - begunAt.current < TAP_TIME;
      setMode(isTap ? "tapped" : "off");
      begunAt.current = null;
    }
  }, []);

  useEffect(() => {
    if (!isPossible || isOtherOn) {
      stop();
      setIsPausing(false);
    }
  }, [isPossible, isOtherOn, stop]);

  // nobody should be heard without knowing it
  useEffect(() => {
    if (!isTalking) {
      return;
    }

    const stopIfHidden = () => document.hidden && stop();
    const stopIfHeld = () => begunAt.current !== null && stop();
    document.addEventListener("visibilitychange", stopIfHidden);
    window.addEventListener("blur", stopIfHeld);
    return () => {
      document.removeEventListener("visibilitychange", stopIfHidden);
      window.removeEventListener("blur", stopIfHeld);
    };
  }, [isTalking, stop]);

  useEffect(() => {
    if (!isTalking && isPausing) {
      const timer = window.setTimeout(() => setIsPausing(false), PAUSE_TIME);
      return () => window.clearTimeout(timer);
    }
  }, [isTalking, isPausing]);

  const { sound, isConnected } = useMicrophone({
    stream,
    isWanted: isPossible && !isOtherOn && (isTalking || isPausing),
    isTalking,
    onError: (error) => {
      stop();
      setIsPausing(false);
      onError(error);
    },
  });

  return {
    status: !isTalking ? "off" : isConnected ? "on" : "connecting",
    isHeld: mode === "held",
    sound,
    press,
    release,
    stop,
  };
}
