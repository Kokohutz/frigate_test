import { useCallback } from "react";

/**
 * Leave parts of a bar out as long as the rest doesn't fit, which depends on the language
 * and on what it says at the moment, too.
 *
 * @param steps What to leave out, one after the other. The bar gets their names as its
 *     data-compact attribute, so with the class group/bar, everything in it can use
 *     group-data-[compact~=name]/bar:hidden
 * @returns The bar's ref. Nothing in the bar may wrap or shrink
 */
export function useCompact(steps: readonly string[]) {
  return useCallback(
    (bar: HTMLElement | null) => {
      if (!bar) {
        return;
      }

      const isTooWide = () => {
        const end =
          bar.getBoundingClientRect().right -
          parseFloat(getComputedStyle(bar).paddingRight);
        return [...bar.children].some(
          (part) => part.getBoundingClientRect().right > end + 0.5,
        );
      };
      const fit = () => {
        bar.dataset.compact = "";

        for (const step of steps) {
          if (!isTooWide()) {
            break;
          }

          bar.dataset.compact += `${step} `;
        }
      };

      const resizes = new ResizeObserver(fit);
      resizes.observe(bar);
      const changes = new MutationObserver(fit);
      changes.observe(bar, {
        childList: true,
        characterData: true,
        subtree: true,
      });
      document.fonts.ready.then(fit);
      fit();

      return () => {
        resizes.disconnect();
        changes.disconnect();
      };
    },
    [steps],
  );
}
