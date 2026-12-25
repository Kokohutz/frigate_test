import { useEffect, useState } from "react";

const SIGNS_OF_LIFE = ["pointermove", "pointerdown", "wheel", "keydown"];

/** Tells whether nobody has used the page for a time, in milliseconds. */
export function useIsIdle(time: number): boolean {
  const [isIdle, setIsIdle] = useState(false);

  useEffect(() => {
    let last = performance.now();
    let timer: number | null = window.setTimeout(check, time);

    function check() {
      const rest = last + time - performance.now();
      timer = rest > 0 ? window.setTimeout(check, rest) : null;
      setIsIdle(timer === null);
    }

    function note(event: Event) {
      // things that move under the pointer cause events, too
      if (
        event.type === "pointermove" &&
        (event as PointerEvent).movementX === 0 &&
        (event as PointerEvent).movementY === 0
      ) {
        return;
      }

      last = performance.now();
      setIsIdle(false);
      timer ??= window.setTimeout(check, time);
    }

    for (const type of SIGNS_OF_LIFE) {
      window.addEventListener(type, note, { capture: true, passive: true });
    }

    return () => {
      for (const type of SIGNS_OF_LIFE) {
        window.removeEventListener(type, note, { capture: true });
      }

      if (timer !== null) {
        window.clearTimeout(timer);
      }
    };
  }, [time]);

  return isIdle;
}
