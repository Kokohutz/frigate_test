import { useEffect, useRef, useState } from "react";
import { canChime, chime } from "@/lib/auto-view/chime";
import { Shot } from "@/lib/auto-view/director";

/** On a busy day, it would only be annoying more often than this. */
const PAUSE = 10_000;

/** Browsers let a page make sounds once somebody has used it. */
const SIGNS_OF_USE = ["click", "keydown"];

/**
 * Plays a sound whenever another camera comes to the front.
 *
 * @returns Whether somebody has to touch the page first
 */
export function useChime(shots: Shot[], isOn: boolean): boolean {
  const [isAllowed, setIsAllowed] = useState(true);
  const known = useRef(new Set<string>());
  const lastTime = useRef(-Infinity);

  useEffect(() => {
    if (!isOn) {
      return;
    }

    let isCurrent = true;
    const check = async () => {
      const isAllowed = await canChime();

      if (isCurrent) {
        setIsAllowed(isAllowed);
      }
    };

    void check();

    for (const type of SIGNS_OF_USE) {
      window.addEventListener(type, check);
    }

    return () => {
      isCurrent = false;

      for (const type of SIGNS_OF_USE) {
        window.removeEventListener(type, check);
      }
    };
  }, [isOn]);

  useEffect(() => {
    const cameras = new Set(shots.map(({ camera }) => camera));
    const hasNews = [...cameras].some((camera) => !known.current.has(camera));
    known.current = cameras;
    const now = performance.now();

    if (isOn && hasNews && now - lastTime.current > PAUSE) {
      lastTime.current = now;
      void chime();
    }
  }, [shots, isOn]);

  return isOn && !isAllowed;
}
