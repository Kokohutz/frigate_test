import { useState } from "react";

/**
 * How much of a long list to show: more whenever its end comes into view.
 *
 * @param step - How many entries to add each time.
 * @returns The number of entries, and the ref for an element at the end.
 */
export function useGrowingCount(step: number) {
  const [count, setCount] = useState(step);

  // A new function each time, so that it looks again after the list has grown
  const end = (element: Element | null) => {
    const observer = new IntersectionObserver(([{ isIntersecting }]) => {
      if (isIntersecting) {
        setCount((count) => count + step);
      }
    });

    if (element) {
      observer.observe(element);
    }

    return () => observer.disconnect();
  };

  return [count, end] as const;
}
