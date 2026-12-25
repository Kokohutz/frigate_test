import { type RefObject, useEffect } from "react";
import { isIOS, isSafari } from "react-device-detect";
import {
  FREEZE_CHECK_INTERVAL,
  FREEZE_RESERVE,
  FreezeWatch,
} from "@/utils/freezeWatch";

/** Lets a live video go on that stands still although there's more of it. */
export function useUnfreezeVideo(
  videoRef: RefObject<HTMLVideoElement | null>,
  isEnabled: boolean,
) {
  useEffect(() => {
    // Safari only starts with a larger reserve, which would look like this
    if (!isEnabled || isSafari || isIOS) {
      return;
    }

    const watch = new FreezeWatch();
    const timer = window.setInterval(() => {
      const video = videoRef.current;

      if (!video || video.paused || video.seeking || !video.buffered.length) {
        return;
      }

      const end = video.buffered.end(video.buffered.length - 1);

      if (watch.check(video.currentTime, end, performance.now())) {
        video.currentTime = end - FREEZE_RESERVE;
      }
    }, FREEZE_CHECK_INTERVAL);

    return () => window.clearInterval(timer);
  }, [videoRef, isEnabled]);
}
