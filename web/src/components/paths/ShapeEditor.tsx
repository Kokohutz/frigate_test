import { KeyboardEvent, PointerEvent, useRef } from "react";
import { useTranslation } from "react-i18next";
import { moveShape, Shape } from "@/lib/paths/shape";
import { Place } from "@/lib/paths/way";
import { Size } from "@/lib/paths/draw";
import { cn } from "@/lib/utils";

/** In pixels. A finger needs more room than there's to see. */
const HANDLE = 7;
const REACH = 22;

/** How far the arrow keys move something, as a share of the picture. */
const STEP = 0.01;
const LARGE_STEP = 0.05;

const DIRECTIONS: Record<string, Place> = {
  ArrowLeft: [-1, 0],
  ArrowRight: [1, 0],
  ArrowUp: [0, -1],
  ArrowDown: [0, 1],
};

/**
 * Keep the page from scrolling away below a finger that drags something. There's also a
 * style for that, but it only works for a picture as a whole, not for what's drawn in it,
 * so nothing relies on it alone.
 */
function holdStill(picture: SVGSVGElement) {
  const stop = (event: TouchEvent) => event.preventDefault();
  // React's own listeners can't do that
  picture.addEventListener("touchstart", stop, { passive: false });
  return () => picture.removeEventListener("touchstart", stop);
}

const TONES = {
  plain: "fill-white/10 stroke-white",
  good: "fill-green-400/20 stroke-green-400",
  muted: "fill-black/35 stroke-neutral-200",
  bad: "fill-red-400/20 stroke-red-400",
};
export type ShapeTone = keyof typeof TONES;

type ShapeEditorProps = {
  shape: Shape;
  size: Size;
  /** What it means, for areas. */
  tone?: ShapeTone;
  /** Its name, if there are several. */
  label?: string;
  /** Somebody is there. */
  isLit?: boolean;
  /** @param isDone Whether it will stay there for now */
  onChange: (shape: Shape, isDone: boolean) => void;
};

/** A line or an area on the picture, to be moved as a whole or by its corners. */
export default function ShapeEditor({
  shape,
  size: { width, height },
  tone = "plain",
  label,
  isLit = false,
  onChange,
}: ShapeEditorProps) {
  const { t } = useTranslation(["views/paths"]);
  const drag = useRef<{ from: Place; shape: Shape; next: Shape } | null>(null);
  const isLine = shape.kind === "line";
  const points = shape.places
    .map(([x, y]) => `${x * width},${y * height}`)
    .join(" ");

  /** @param corner Which one moves, null for all of them */
  const handlers = (corner: number | null) => ({
    onPointerDown: (event: PointerEvent<SVGElement>) => {
      if (event.button === 0) {
        event.currentTarget.setPointerCapture(event.pointerId);
        drag.current = {
          from: [event.clientX, event.clientY],
          shape,
          next: shape,
        };
      }
    },
    onPointerMove: (event: PointerEvent<SVGElement>) => {
      if (drag.current) {
        const { from, shape } = drag.current;
        drag.current.next = moveShape(shape, corner, [
          (event.clientX - from[0]) / width,
          (event.clientY - from[1]) / height,
        ]);
        onChange(drag.current.next, false);
      }
    },
    onLostPointerCapture: () => {
      if (drag.current) {
        onChange(drag.current.next, true);
        drag.current = null;
      }
    },
    onKeyDown: (event: KeyboardEvent<SVGElement>) => {
      const direction = DIRECTIONS[event.key];

      if (direction) {
        const step = event.shiftKey ? LARGE_STEP : STEP;
        event.preventDefault();
        onChange(
          moveShape(shape, corner, [direction[0] * step, direction[1] * step]),
          true,
        );
      }
    },
  });

  const body = {
    ...handlers(null),
    tabIndex: 0,
    role: "slider",
    "aria-label": label ?? (isLine ? t("shape.line") : t("shape.area")),
    ...describe(centerOf(shape)),
  };

  /** Two numbers don't fit into the value of a slider, so the text has them. */
  function describe([x, y]: Place) {
    return {
      "aria-valuenow": Math.round(x * 100),
      "aria-valuetext": t("shape.position", {
        left: Math.round(x * 100),
        top: Math.round(y * 100),
      }),
    };
  }

  return (
    <svg
      ref={holdStill}
      className="pointer-events-none absolute inset-0 size-full touch-none overflow-visible"
      viewBox={`0 0 ${width} ${height}`}
    >
      <g
        {...body}
        className="group pointer-events-auto cursor-move outline-none"
      >
        {isLine ? (
          <>
            <polyline
              points={points}
              className="stroke-black/60 stroke-[7]"
              strokeLinecap="round"
            />
            <polyline
              points={points}
              className="stroke-white stroke-[3] group-focus-visible:stroke-selected"
              strokeLinecap="round"
            />
            <polyline
              points={points}
              className="stroke-transparent"
              strokeWidth={2 * REACH}
            />
          </>
        ) : (
          <>
            <polygon
              points={points}
              className="fill-none stroke-black/60 stroke-[6]"
              strokeLinejoin="round"
            />
            <polygon
              points={points}
              className={cn(
                "stroke-2 transition-[fill,stroke] duration-200 group-focus-visible:stroke-selected",
                TONES[tone],
                isLit && "fill-green-400/50 stroke-[4]",
              )}
              strokeLinejoin="round"
            />
          </>
        )}
      </g>
      {shape.places.map((place, i) => (
        <g
          key={i}
          {...handlers(i)}
          tabIndex={0}
          role="slider"
          aria-label={
            (label ? `${label}: ` : "") +
            (isLine
              ? t("shape.end", { number: i + 1 })
              : t("shape.corner", { number: i + 1 }))
          }
          {...describe(place)}
          className={cn(
            "group pointer-events-auto outline-none",
            "cursor-grab active:cursor-grabbing",
          )}
        >
          <circle
            cx={place[0] * width}
            cy={place[1] * height}
            r={REACH}
            className="fill-transparent"
          />
          <circle
            cx={place[0] * width}
            cy={place[1] * height}
            r={HANDLE}
            className="fill-white stroke-black/60 stroke-2 group-focus-visible:fill-selected group-focus-visible:stroke-white"
          />
        </g>
      ))}
    </svg>
  );
}

function centerOf({ places }: Shape): Place {
  const mean = (values: number[]) =>
    values.reduce((sum, value) => sum + value, 0) / values.length;
  return [mean(places.map(([x]) => x)), mean(places.map(([, y]) => y))];
}
