import { RefObject, useEffect, useMemo, useRef } from "react";
import PictureFrame from "@/components/detection/PictureFrame";
import { DynamicVideoController } from "@/components/player/dynamic/DynamicVideoController";
import { LINE_COLORS } from "@/lib/paths/draw";
import { kindOf } from "@/lib/paths/kinds";
import { Shape } from "@/lib/paths/shape";
import { placeAt, stepAt, STRIDE, Way } from "@/lib/paths/way";

/** How high the drawing is, whatever the size of the video. */
const HEIGHT = 1000;

/** How much of the way stands out, in seconds until now. */
const TRAIL = 15;

type WayOverlayProps = {
  way: Way | null;
  shape: Shape | null;
  /** The width of the video by its height. */
  aspect: number;
  controller: RefObject<DynamicVideoController | null>;
  /** How much later a recording shows something than the detection, in seconds. */
  delay: number;
};

/** Shows on a recording where somebody goes, and what they cross. */
export default function WayOverlay({
  way,
  shape,
  aspect,
  controller,
  delay,
}: WayOverlayProps) {
  const marker = useRef<SVGCircleElement | null>(null);
  const trail = useRef<SVGPolylineElement | null>(null);
  const width = aspect * HEIGHT;
  const line = useMemo(() => way && pointsOf(way, width), [way, width]);
  const color = way ? LINE_COLORS[kindOf(way.object.label)] : undefined;

  useEffect(() => {
    if (!way) {
      return;
    }

    const lengths = lengthsOf(way, width);
    const lengthAt = (time: number) => {
      const [next, share] = stepAt(way, time);
      const last = lengths[Math.max(0, next / STRIDE - 1)];
      return last + (lengths[next / STRIDE] - last) * share;
    };

    let request = requestAnimationFrame(function move() {
      request = requestAnimationFrame(move);

      if (!marker.current || !trail.current || !controller.current) {
        return;
      }

      const time = controller.current.getCurrentTimestamp() - delay;
      const { start_time, end_time } = way.object;
      const [x, y] = placeAt(way, time);
      const isThere = start_time <= time && time <= end_time;
      marker.current.setAttribute("cx", String(x * width));
      marker.current.setAttribute("cy", String(y * HEIGHT));
      marker.current.style.opacity = isThere ? "1" : "0";

      const from = lengthAt(time - TRAIL);
      const length = lengthAt(time) - from;
      const all = lengths[lengths.length - 1];
      trail.current.style.strokeDasharray = `${length} ${all + 1}`;
      trail.current.style.strokeDashoffset = String(-from);
      trail.current.style.opacity = length > 0 ? "1" : "0";
    });

    return () => cancelAnimationFrame(request);
  }, [way, width, controller, delay]);

  const corners = shape?.places
    .map(([x, y]) => `${x * width},${y * HEIGHT}`)
    .join(" ");

  return (
    <PictureFrame className="z-10" aspect={aspect}>
      <svg
        className="absolute inset-0 size-full"
        viewBox={`0 0 ${width} ${HEIGHT}`}
        fill="none"
        strokeLinecap="round"
        strokeLinejoin="round"
        aria-hidden
      >
        {shape?.kind === "line" && (
          <polyline
            points={corners}
            className="stroke-white/80"
            strokeWidth={5}
          />
        )}
        {shape?.kind === "area" && (
          <polygon
            points={corners}
            className="stroke-white/80"
            strokeWidth={4}
          />
        )}
        {line && (
          <>
            <polyline
              points={line}
              className="stroke-black/40"
              strokeWidth={7}
            />
            <polyline
              points={line}
              stroke={color}
              strokeOpacity={0.6}
              strokeWidth={4}
            />
            <polyline
              ref={trail}
              points={line}
              stroke={color}
              strokeWidth={9}
            />
            <circle
              ref={marker}
              r={11}
              fill={color}
              className="stroke-white transition-opacity"
              strokeWidth={4}
            />
          </>
        )}
      </svg>
    </PictureFrame>
  );
}

function pointsOf({ points }: Way, width: number): string {
  const texts: string[] = [];

  for (let i = 0; i < points.length; i += STRIDE) {
    texts.push(
      `${(points[i + 1] * width).toFixed(1)},${(points[i + 2] * HEIGHT).toFixed(1)}`,
    );
  }

  return texts.join(" ");
}

/** How long the way is up to each of its points. */
function lengthsOf({ points }: Way, width: number): Float32Array {
  const lengths = new Float32Array(points.length / STRIDE);

  for (let i = 1; i < lengths.length; i++) {
    const at = i * STRIDE;
    lengths[i] =
      lengths[i - 1] +
      Math.hypot(
        (points[at + 1] - points[at + 1 - STRIDE]) * width,
        (points[at + 2] - points[at + 2 - STRIDE]) * HEIGHT,
      );
  }

  return lengths;
}
