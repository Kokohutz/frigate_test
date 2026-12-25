import { RefObject, useLayoutEffect, useRef } from "react";
import { Rect, Size } from "@/lib/auto-view/layout";

const TIME = 450;
const EASING = "cubic-bezier(0.16, 1, 0.3, 1)";

/**
 * Lets an element glide to its new place on the screen. It gets its new size at once
 * and is only drawn elsewhere for a moment, which is cheap even for a video. Its
 * transform-origin has to be at the top left.
 *
 * @param isShown Nobody sees where it was before otherwise
 */
export function useGlide(
  element: RefObject<HTMLElement | null>,
  place: Rect,
  screen: Size,
  isShown: boolean,
): void {
  const last = useRef({ place, screen, isShown });

  useLayoutEffect(() => {
    const former = last.current;
    last.current = { place, screen, isShown };

    if (
      !element.current ||
      !isShown ||
      !former.isShown ||
      former.place === place ||
      // when the window changes its size, everything has to follow at once
      former.screen !== screen ||
      window.matchMedia("(prefers-reduced-motion: reduce)").matches
    ) {
      return;
    }

    // it may still be on its way from the last time
    const { a, d, e, f } = new DOMMatrix(
      getComputedStyle(element.current).transform,
    );
    const x = former.place.left + e - place.left;
    const y = former.place.top + f - place.top;
    const scaleX = (former.place.width * a) / place.width;
    const scaleY = (former.place.height * d) / place.height;

    if (
      Math.hypot(x, y) >= 1 ||
      Math.abs(scaleX - 1) > 0.01 ||
      Math.abs(scaleY - 1) > 0.01
    ) {
      element.current.animate(
        [
          {
            transform: `translate(${x}px, ${y}px) scale(${scaleX}, ${scaleY})`,
          },
          { transform: "none" },
        ],
        { duration: TIME, easing: EASING },
      );
    }
  }, [element, place, screen, isShown]);
}
