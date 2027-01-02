import { useEffect, useState } from "react";
import { isDesktop } from "react-device-detect";
import { useLocation } from "react-router-dom";
import { useAwaited } from "@/hooks/use-awaited";
import { useDeviceDetection } from "@/hooks/use-device-detection";
import { useServerHelp } from "@/hooks/use-server-help";
import { secondLook } from "@/lib/browser-detection/secondLook";
import { serverLink } from "@/lib/browser-detection/serverLink";
import { liveListening } from "@/lib/sound-recognition/liveListening";
import { packageWork } from "@/lib/package-recognition/packageWork";
import { peopleWork } from "@/lib/people-recognition/peopleWork";
import { pictureWork } from "@/lib/picture-search/pictureWork";
import { plateWork } from "@/lib/plate-recognition/plateWork";
import { soundWork } from "@/lib/sound-recognition/soundWork";

/** People often switch to another tab for a moment only. */
const AWAY_AFTER = 30_000;

/** Lets this device look at pictures for the server while the app is open. */
export default function ServerHelper() {
  const { isOn: isDetecting } = useDeviceDetection();
  const {
    isWanted,
    isWantedForRecordings,
    isWantedForPeople,
    isWantedForPlates,
    isWantedForPackages,
    isWantedForSearch,
    isWantedForSounds,
    listening,
    hasTime,
    isOn,
  } = useServerHelp();
  const { pathname } = useLocation();
  const awaited = useAwaited();
  const isAway = useIsAway();
  // the live view is where phones and tablets detect anyway
  const isRightPlace = isDesktop || ["/", "/auto-view"].includes(pathname);
  const isAble = isDetecting && isOn && !isAway;
  const isActive = isAble && isWanted && isRightPlace;
  const areNamesUrgent = awaited === "people";
  const arePlatesUrgent = awaited === "plates";
  const arePicturesUrgent = awaited === "pictures";
  const isRecognizing =
    isAble && isWantedForPeople && (hasTime || areNamesUrgent);
  const isReading = isAble && isWantedForPlates && (hasTime || arePlatesUrgent);
  // their model is too large for phones, whoever waits for them
  const isComparing = isAble && isWantedForPackages && hasTime;
  const isDescribing = isAble && isWantedForSearch && hasTime;
  const isListening = isAble && isWantedForSounds;
  const isListeningAgain = isListening && isRightPlace;
  // it starts anew if something else is wanted
  const wishes = JSON.stringify(listening);

  // what somebody waits for comes first, as the others take turns from then on
  useEffect(() => {
    if (isRecognizing && areNamesUrgent) {
      return peopleWork.request("full");
    }
  }, [isRecognizing, areNamesUrgent]);

  useEffect(() => {
    if (isReading && arePlatesUrgent) {
      return plateWork.request("full");
    }
  }, [isReading, arePlatesUrgent]);

  useEffect(() => {
    if (isDescribing && arePicturesUrgent) {
      return pictureWork.request("full");
    }
  }, [isDescribing, arePicturesUrgent]);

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

  useEffect(() => {
    if (isRecognizing) {
      return peopleWork.request("spare");
    }
  }, [isRecognizing]);

  useEffect(() => {
    if (isReading) {
      return plateWork.request("spare");
    }
  }, [isReading]);

  useEffect(() => {
    if (isComparing) {
      return packageWork.request("spare");
    }
  }, [isComparing]);

  useEffect(() => {
    if (isDescribing) {
      return pictureWork.request("spare");
    }
  }, [isDescribing]);

  useEffect(() => {
    if (isListening) {
      // wherever there's a live video, its sound has come along with it
      liveListening.start(Object.keys(JSON.parse(wishes)));
      return () => liveListening.stop();
    }
  }, [isListening, wishes]);

  useEffect(() => {
    if (isListeningAgain) {
      // whatever else there is would take phones a lot of data
      soundWork.isBrief = !hasTime;
      return soundWork.request("spare");
    }
  }, [isListeningAgain, hasTime]);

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
