import { ReactNode, useCallback, useEffect, useRef, useState } from "react";
import { useResizeObserver } from "@/hooks/resize-observer";
import { cn } from "@/lib/utils";

type ScrollRowProps = {
  className?: string;
  /** What is chosen, so that it's moved into view. */
  active?: string;
  children: ReactNode;
};

/**
 * A row, such as one of tabs, that scrolls sideways if there isn't enough room. It fades
 * out at the sides where it goes on, instead of ending in the middle of a word.
 */
export function ScrollRow({ className, active, children }: ScrollRowProps) {
  const rowRef = useRef<HTMLDivElement>(null);
  const contentRef = useRef<HTMLDivElement>(null);
  const [{ width }] = useResizeObserver(rowRef);
  const [{ width: contentWidth }] = useResizeObserver(contentRef);
  const [hidden, setHidden] = useState({ left: false, right: false });

  const measure = useCallback(() => {
    const row = rowRef.current;

    if (!row) {
      return;
    }

    const left = row.scrollLeft > 1;
    const right = row.scrollLeft + row.clientWidth < row.scrollWidth - 1;
    setHidden((last) =>
      last.left === left && last.right === right ? last : { left, right },
    );
  }, []);

  useEffect(measure, [measure, width, contentWidth]);

  useEffect(() => {
    const row = rowRef.current;
    const chosen = row?.querySelector<HTMLElement>(
      '[data-state="on"], [data-state="active"], [aria-current="true"]',
    );

    if (row && chosen && width) {
      const outer = row.getBoundingClientRect();
      const inner = chosen.getBoundingClientRect();
      const FADE = 32;

      // scrollIntoView() would also move the page
      if (inner.left < outer.left + FADE) {
        row.scrollLeft += inner.left - outer.left - FADE;
      } else if (inner.right > outer.right - FADE) {
        row.scrollLeft += inner.right - outer.right + FADE;
      }
    }
  }, [active, width, contentWidth]);

  return (
    <div
      ref={rowRef}
      onScroll={measure}
      className={cn(
        "no-scrollbar min-w-0 overflow-x-auto whitespace-nowrap",
        hidden.left &&
          hidden.right &&
          "[mask-image:linear-gradient(to_right,transparent,black_2rem,black_calc(100%-2rem),transparent)]",
        hidden.left &&
          !hidden.right &&
          "[mask-image:linear-gradient(to_right,transparent,black_2rem)]",
        !hidden.left &&
          hidden.right &&
          "[mask-image:linear-gradient(to_left,transparent,black_2rem)]",
        className,
      )}
    >
      <div ref={contentRef} className="w-max min-w-full">
        {children}
      </div>
    </div>
  );
}
