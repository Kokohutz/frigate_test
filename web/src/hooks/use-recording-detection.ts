import axios from "axios";
import { useCallback, useEffect, useRef, useState } from "react";
import { useTranslation } from "react-i18next";
import { toast } from "sonner";
import useSWR, { useSWRConfig } from "swr";
import { useDeviceDetection } from "@/hooks/use-device-detection";
import { useIsAdmin } from "@/hooks/use-is-admin";
import { useLiveFollow } from "@/hooks/use-live-follow";
import { useUserPersistence } from "@/hooks/use-user-persistence";
import {
  readSavedObject,
  SavedObjectAnswer,
} from "@/lib/browser-detection/identify";
import { RecordedObjects, Recording } from "@/lib/browser-detection/recording";
import { TrackedObject } from "@/lib/browser-detection/tracker";

export type RecordingDetection = ReturnType<typeof useRecordingDetection>;

/** How much of the day to ask the server about at once, in seconds. */
const PERIOD = 300;
/** It may still find out more about what has just happened, in milliseconds. */
const REFRESH_INTERVAL = 15_000;

/** The view would turn too quickly for anybody to see something. */
const MAX_FOLLOWED_RATE = 2;

/**
 * Lets this device find the objects in a recording, and tell which are saved.
 *
 * @param recording What's played, undefined if that isn't wanted at all
 * @param video Plays it, null while it isn't on screen
 * @param isCovered Something else is drawn on the picture
 */
export function useRecordingDetection(
  recording: Recording | undefined,
  video: HTMLVideoElement | null,
  isCovered: boolean,
) {
  const { t } = useTranslation(["views/live"]);
  const { mutate: mutateAll } = useSWRConfig();
  const isAdmin = useIsAdmin();
  const { detection, isOn, setIsOn } = useDeviceDetection();
  const [isWanted, setIsWanted, isLoaded] = useUserPersistence<boolean>(
    "recording-objects",
    true,
  );
  const hasBoxes = isOn && isLoaded && isWanted !== false;

  const [rate, setRate] = useState(1);
  const [isTooFast, setIsTooFast] = useState(false);
  const follow = useLiveFollow(
    "recording-auto-follow",
    isCovered || isTooFast || rate > MAX_FOLLOWED_RATE,
  );
  const { isAutomatic, selectedId, select, setLiveObjects, setPicture } =
    follow;
  const { getCloseView, subscribeView } = follow;
  const isActive = hasBoxes || isAutomatic;

  useEffect(() => setPicture(video), [video, setPicture]);

  const [objects, setObjects] = useState<RecordedObjects | null>(null);
  const [period, setPeriod] = useState<number | null>(null);

  // after a jump, somebody who's still in the picture remains the chosen one
  const selected = useRef<{ id: number | null; savedId: string | null }>({
    id: null,
    savedId: null,
  });

  useEffect(() => {
    const object = objects?.tracker.at().find(({ id }) => id === selectedId);
    selected.current = { id: selectedId, savedId: object?.eventId ?? null };
  }, [objects, selectedId]);

  useEffect(() => {
    if (!recording || !video || !isActive) {
      return;
    }

    const viewOf = () => getCloseView(video);
    const recorded = new RecordedObjects(video, recording, viewOf, {
      onLook: (time) => {
        setPeriod(Math.floor(time / PERIOD));
        const { id, savedId } = selected.current;

        if (id === null) {
          return;
        }

        const found = recorded.tracker.at();
        const object = found.find((object) => object.id === id);

        if (object) {
          selected.current.savedId = object.eventId;
        } else if (savedId) {
          const sameObject = found.find(({ eventId }) => eventId === savedId);

          if (sameObject) {
            select(sameObject.id);
          }
        }
      },
      onJump: () => {
        if (!selected.current.savedId) {
          select(null);
        }
      },
      onTooFast: setIsTooFast,
    });
    setObjects(recorded);
    setLiveObjects(recorded);
    const unsubscribe = subscribeView(() => recorded.noteView());

    const updateRate = () => setRate(video.playbackRate);
    updateRate();
    video.addEventListener("ratechange", updateRate);

    return () => {
      video.removeEventListener("ratechange", updateRate);
      unsubscribe();
      recorded.close();
      setObjects(null);
      setLiveObjects(null);
      setIsTooFast(false);
    };
  }, [
    recording,
    video,
    isActive,
    select,
    setLiveObjects,
    getCloseView,
    subscribeView,
  ]);

  const { data: saved, mutate } = useSWR<SavedObjectAnswer[]>(
    recording && objects && period !== null
      ? [
          `${recording.camera.name}/objects`,
          { after: period * PERIOD, before: (period + 1) * PERIOD },
        ]
      : null,
    {
      keepPreviousData: true,
      revalidateOnFocus: false,
      refreshInterval:
        period !== null && (period + 1.5) * PERIOD > Date.now() / 1000
          ? REFRESH_INTERVAL
          : 0,
    },
  );

  useEffect(() => {
    if (saved) {
      objects?.setSaved(saved.map(readSavedObject));
    }
  }, [objects, saved]);

  const setHasBoxes = useCallback(
    (hasBoxes: boolean) => {
      setIsWanted(hasBoxes);

      if (hasBoxes) {
        setIsOn(true);
      }
    },
    [setIsWanted, setIsOn],
  );

  const save = useCallback(
    async (object: TrackedObject) => {
      try {
        await objects!.save(object);
      } catch (error) {
        const isGone =
          axios.isAxiosError(error) && error.response?.status === 404;
        toast.error(
          isGone
            ? t("deviceDetection.object.recordingGone")
            : t("deviceDetection.object.saveFailed"),
          { position: "top-center" },
        );
        return;
      }

      void mutate();
      // it's in the lists of this page as well now
      void mutateAll(isListOfObjects);
    },
    [objects, mutate, mutateAll, t],
  );

  return {
    detection,
    /** What was found, null while this device doesn't look. */
    objects,
    hasBoxes,
    setHasBoxes,
    /** This device can't keep up, so its boxes would be at the wrong places. */
    isTooFast,
    follow,
    /** It's played too fast for that, on any device. */
    isTooFastToFollow: rate > MAX_FOLLOWED_RATE,
    /** Undefined for those who may not. */
    save: isAdmin ? save : undefined,
  };
}

function isListOfObjects(key: unknown): boolean {
  const path: unknown = Array.isArray(key) ? key[0] : key;
  return typeof path === "string" && /^(review|event)/.test(path);
}
