import { useEffect, useRef } from "react";
import useDeepMemo from "@/hooks/use-deep-memo";
import { DensityMap } from "@/lib/paths/density";
import { alphaFor, drawHeads, drawWays, Size } from "@/lib/paths/draw";
import { isThere, Way } from "@/lib/paths/way";

const MAX_SCALE = 2;

/** With more ways than that, single lines don't tell anything any more. */
const MAX_LINES = 400;

type WaysCanvasProps = {
  className?: string;
  ways: Way[];
  size: Size;
};

/** Draws where objects went. More of them can come at any time. */
export default function WaysCanvas({ className, ways, size }: WaysCanvasProps) {
  const goneCanvas = useRef<HTMLCanvasElement | null>(null);
  const thereCanvas = useRef<HTMLCanvasElement | null>(null);
  const density = useRef<DensityMap | null>(null);

  // only those who are still there have to be drawn again and again
  const gone = useDeepMemo(ways.filter(({ object }) => !isThere(object)));
  const there = useDeepMemo(ways.filter(({ object }) => isThere(object)));

  useEffect(() => {
    if (!goneCanvas.current || !size.width || !size.height) {
      return;
    }

    if (gone.length > MAX_LINES) {
      if (density.current?.size !== size) {
        density.current = new DensityMap(size);
      }

      density.current.update(gone);
      density.current.draw(goneCanvas.current);
    } else {
      density.current = null;
      drawWays(
        clear(goneCanvas.current, size),
        gone,
        size,
        alphaFor(gone, size),
      );
    }
  }, [gone, size]);

  useEffect(() => {
    if (thereCanvas.current && size.width && size.height) {
      drawHeads(clear(thereCanvas.current, size), there, size);
    }
  }, [there, size]);

  return (
    <div className={className} aria-hidden>
      <canvas ref={goneCanvas} className="absolute inset-0 size-full" />
      <canvas ref={thereCanvas} className="absolute inset-0 size-full" />
    </div>
  );
}

function clear(canvas: HTMLCanvasElement, { width, height }: Size) {
  const context = canvas.getContext("2d")!;
  const scale = Math.min(MAX_SCALE, window.devicePixelRatio);
  // this also takes back all settings
  canvas.width = Math.round(width * scale);
  canvas.height = Math.round(height * scale);
  context.scale(scale, scale);
  return context;
}
