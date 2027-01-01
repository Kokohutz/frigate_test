import { useEffect, useRef } from "react";
import { useSharpZoom } from "@/hooks/use-sharp-zoom";
import { useZoom } from "@/hooks/use-zoom";
import type { PictureElement } from "@/lib/browser-detection/pictures";
import { SharpZoom } from "@/lib/sharp-zoom/sharpZoom";
import { cn } from "@/lib/utils";

type SharpLayerProps = {
  className?: string;
  /** Null while there's none. */
  picture: PictureElement | null;
};

/** Covers a picture that's shown larger than it is with a sharper version of it. */
export default function SharpLayer({ className, picture }: SharpLayerProps) {
  const { isOn } = useSharpZoom();
  const zoom = useZoom();
  const holder = useRef<HTMLDivElement>(null);
  const isActive = isOn && picture !== null;

  useEffect(() => {
    if (!isActive) {
      return;
    }

    const sharp = new SharpZoom(picture, holder.current!, zoom);
    return () => sharp.close();
  }, [isActive, picture, zoom]);

  return isActive ? (
    <div
      ref={holder}
      className={cn("pointer-events-none absolute inset-0", className)}
      aria-hidden
    />
  ) : null;
}
