import { useCallback, useState } from "react";
import { LiveObjects, useDeviceDetection } from "@/hooks/use-device-detection";
import { useFollow } from "@/hooks/use-follow";
import { useUserPersistence } from "@/hooks/use-user-persistence";

export type LiveFollow = ReturnType<typeof useLiveFollow>;

/**
 * What the view of a camera follows, as chosen by whoever watches it.
 *
 * @param settingKey For remembering whether to follow everything that moves
 * @param isBlocked The picture has to stay as it is
 */
export function useLiveFollow(settingKey: string, isBlocked: boolean) {
  const { isOn, setIsOn } = useDeviceDetection();
  const [liveObjects, setLiveObjects] = useState<LiveObjects | null>(null);
  const [selectedId, setSelectedId] = useState<number | null>(null);
  const [isFollowingSelected, setIsFollowingSelected] = useState(false);

  const [isWanted, setIsWanted] = useUserPersistence<boolean>(
    settingKey,
    false,
  );
  const [isPaused, setIsPaused] = useState(false);
  const isAutomatic = isOn && isWanted === true && !isPaused;

  const select = useCallback((id: number | null) => {
    setSelectedId(id);

    if (id === null) {
      setIsFollowingSelected(false);
    }
  }, []);

  /** Another player finds its own objects. */
  const changeLiveObjects = useCallback(
    (objects: LiveObjects | null) => {
      setLiveObjects(objects);
      select(null);
    },
    [select],
  );

  const setIsAutomatic = useCallback(
    (isAutomatic: boolean) => {
      setIsWanted(isAutomatic);
      setIsPaused(false);

      if (isAutomatic) {
        setIsOn(true);
      }
    },
    [setIsWanted, setIsOn],
  );

  const takeOver = useCallback(() => {
    // somebody wants another view now, but not every time from now on
    setIsPaused(true);
    setIsFollowingSelected(false);
  }, []);

  const showAll = useCallback(() => {
    setIsAutomatic(false);
    setIsFollowingSelected(false);
  }, [setIsAutomatic]);

  let target: number | "all" | null = null;

  if (!isBlocked) {
    if (isFollowingSelected) {
      target = selectedId;
    } else if (isAutomatic) {
      target = "all";
    }
  }

  const { wrapperProps, isZoomed, view } = useFollow({
    liveObjects,
    target,
    onTakeOver: takeOver,
  });

  return {
    /** For the TransformWrapper around the player. */
    wrapperProps,
    /** What this device finds in the picture, null while it doesn't look. */
    liveObjects,
    setLiveObjects: changeLiveObjects,
    /** The object that somebody wants to know more about. */
    selectedId,
    select,
    isFollowingSelected,
    setIsFollowingSelected,
    /** Whether everything that moves is followed. */
    isAutomatic,
    setIsAutomatic,
    isZoomed,
    view,
    /** Back to the whole picture. */
    showAll,
  };
}
