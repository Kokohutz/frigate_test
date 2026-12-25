import { MouseEvent, PointerEvent, useCallback, useRef } from "react";

/** Nobody holds still, least of all a finger. */
const MAX_MOVEMENT = 6;

/** Tells a click from the end of a drag, after which browsers send one as well. */
export function useTap() {
  const pressedAt = useRef({ x: 0, y: 0 });

  const onPointerDown = useCallback((event: PointerEvent) => {
    pressedAt.current = { x: event.clientX, y: event.clientY };
  }, []);

  const isTap = useCallback((event: MouseEvent) => {
    const { x, y } = pressedAt.current;

    return (
      // a key press has no place
      event.detail === 0 ||
      Math.hypot(event.clientX - x, event.clientY - y) <= MAX_MOVEMENT
    );
  }, []);

  return { onPointerDown, isTap };
}
