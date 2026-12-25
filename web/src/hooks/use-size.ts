import { useCallback, useState } from "react";
import { Size } from "@/lib/paths/draw";

/** Tells how large an element is, which gets the first returned value as its ref. */
export function useSize() {
  const [size, setSize] = useState<Size>({ width: 0, height: 0 });

  const ref = useCallback((element: Element | null) => {
    if (!element) {
      return;
    }

    const observer = new ResizeObserver(([{ contentRect }]) =>
      setSize({ width: contentRect.width, height: contentRect.height }),
    );
    observer.observe(element);
    return () => observer.disconnect();
  }, []);

  return [ref, size] as const;
}
