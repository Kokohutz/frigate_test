import NoSleep from "nosleep.js";
import { useEffect } from "react";

/** Keeps the screen of this device on, as long as the page is there. */
export function useScreenAwake(): void {
  useEffect(() => {
    if (!("wakeLock" in navigator)) {
      return playAwake();
    }

    let isWanted = true;
    let lock: WakeLockSentinel | null = null;

    // the browser gives it up whenever the page is out of sight
    const request = async () => {
      if (document.visibilityState !== "visible" || lock?.released === false) {
        return;
      }

      try {
        const granted = await navigator.wakeLock.request("screen");

        if (isWanted) {
          lock = granted;
        } else {
          void granted.release();
        }
      } catch {
        // with little power left, the screen may go off
      }
    };

    void request();
    document.addEventListener("visibilitychange", request);

    return () => {
      isWanted = false;
      document.removeEventListener("visibilitychange", request);
      void lock?.release();
    };
  }, []);
}

/**
 * Browsers only keep the screen on for pages with HTTPS. Without that, a video that
 * nobody sees does it, but only after somebody has touched the page.
 */
function playAwake(): () => void {
  const noSleep = new NoSleep();
  const start = () => void noSleep.enable().catch(() => undefined);
  document.addEventListener("pointerdown", start, { once: true });

  return () => {
    document.removeEventListener("pointerdown", start);
    noSleep.disable();
  };
}
