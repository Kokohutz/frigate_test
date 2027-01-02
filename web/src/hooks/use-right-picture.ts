import { type RefObject, useEffect } from "react";
import { isIOS, isSafari } from "react-device-detect";
import { watchPictures } from "@/lib/browser-detection/pictures";

/** How far the picture may be ahead of the clock at the usual speed, in seconds. */
const MAX_AHEAD = 0.5;

/** The browser may still tell about one from before a jump, in milliseconds. */
const PATIENCE = 100;

/** If that many jumps don't help, the clock will get there sooner or later. */
const MAX_TRIES = 10;

/**
 * Makes sure that a recording shows the right picture after a jump.
 *
 * Sometimes, Chromium takes the pictures at the new place for late ones and drops them.
 * Then it shows one from some seconds later, which stands still until the clock gets
 * there. Another jump to the same place gets it out of that.
 */
export function useRightPicture(videoRef: RefObject<HTMLVideoElement | null>) {
  useEffect(() => {
    const video = videoRef.current;

    // Safari doesn't do that, and its pictures may have times of their own
    if (!video || isSafari || isIOS) {
      return;
    }

    /** The one on screen, in seconds from the start of the video. */
    let pictureTime = 0;
    let tries = 0;
    let timer: number | undefined;

    const jumpAgain = () => {
      // During a jump, that's checked at its end. Nobody tells about pictures in a page
      // that can't be seen
      if (!video.seeking && !document.hidden && tries < MAX_TRIES) {
        tries++;
        const { currentTime } = video;
        video.currentTime = currentTime;
      }
    };

    const check = () => {
      window.clearTimeout(timer);
      const ahead = pictureTime - video.currentTime;

      if (ahead > MAX_AHEAD * Math.max(1, video.playbackRate)) {
        timer = window.setTimeout(jumpAgain, PATIENCE);
      } else {
        tries = 0;
      }
    };

    const stopWatching = watchPictures(video, (time) => {
      pictureTime = time;
      check();
    });

    const onEmptied = () => {
      // times in another video mean something else
      pictureTime = 0;
      check();
    };
    video.addEventListener("seeked", check);
    video.addEventListener("emptied", onEmptied);

    return () => {
      stopWatching();
      window.clearTimeout(timer);
      video.removeEventListener("seeked", check);
      video.removeEventListener("emptied", onEmptied);
    };
  }, [videoRef]);
}
