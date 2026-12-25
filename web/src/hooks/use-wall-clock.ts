import { useEffect, useState } from "react";
import { serverClock } from "@/lib/auto-view/serverClock";

/**
 * The time by the server's clock, in milliseconds. It moves on whenever a new part of
 * it begins, like the next minute.
 *
 * @param step How long such a part is, in milliseconds
 */
export function useWallClock(step: number): number {
  const [time, setTime] = useState(() => serverClock.now());

  useEffect(() => {
    let timer: number;
    const update = () => {
      const now = serverClock.now();
      setTime(now);
      // a timer may go off a little early
      timer = window.setTimeout(update, step - (now % step) + 10);
    };

    update();
    return () => window.clearTimeout(timer);
  }, [step]);

  return time;
}
