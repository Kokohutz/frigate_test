import { useEffect, useState } from "react";
import { isDesktop } from "react-device-detect";
import { useLocation } from "react-router-dom";
import { useDeviceDetection } from "@/hooks/use-device-detection";
import { useServerHelp } from "@/hooks/use-server-help";
import { secondLook } from "@/lib/browser-detection/secondLook";
import { serverLink } from "@/lib/browser-detection/serverLink";

/** People often switch to another tab for a moment only. */
const AWAY_AFTER = 30_000;

/** Lets this device look at pictures for the server while the app is open. */
export default function ServerHelper() {
  const { isOn: isDetecting } = useDeviceDetection();
  const { isWanted, isWantedForRecordings, isOn } = useServerHelp();
  const { pathname } = useLocation();
  const isAway = useIsAway();
  // the live view is where phones and tablets detect anyway
  const isRightPlace = isDesktop || ["/", "/auto-view"].includes(pathname);
  const isActive = isDetecting && isWanted && isOn && isRightPlace && !isAway;

  useEffect(() => {
    if (isActive) {
      serverLink.start();
      return () => serverLink.stop();
    }
  }, [isActive]);

  useEffect(() => {
    if (isActive && isWantedForRecordings) {
      return secondLook.request("spare");
    }
  }, [isActive, isWantedForRecordings]);

  return null;
}

/** Whether nobody has seen this page for a while. */
function useIsAway(): boolean {
  const [isAway, setIsAway] = useState(document.hidden);

  useEffect(() => {
    let timer: number | undefined;
    const update = () => {
      window.clearTimeout(timer);

      if (document.hidden) {
        timer = window.setTimeout(() => setIsAway(true), AWAY_AFTER);
      } else {
        setIsAway(false);
      }
    };
    document.addEventListener("visibilitychange", update);

    return () => {
      document.removeEventListener("visibilitychange", update);
      window.clearTimeout(timer);
    };
  }, []);

  return isAway;
}
