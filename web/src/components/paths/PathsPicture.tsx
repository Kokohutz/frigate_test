import { PointerEvent, ReactNode, useRef, useState } from "react";
import { useTranslation } from "react-i18next";
import { baseUrl } from "@/api/baseUrl";
import PictureFrame from "@/components/detection/PictureFrame";
import { useDirectionText } from "@/hooks/use-direction-text";
import { useSize } from "@/hooks/use-size";
import { angleTo } from "@/lib/paths/direction";
import { Size, wayNear } from "@/lib/paths/draw";
import { Area, Line, Side } from "@/lib/paths/hits";
import { Shape } from "@/lib/paths/shape";
import { Place, Way } from "@/lib/paths/way";
import { cn } from "@/lib/utils";
import DirectionArrow from "./DirectionArrow";
import MarkedWay from "./MarkedWay";
import ShapeEditor from "./ShapeEditor";
import WaysCanvas from "./WaysCanvas";

/** How close to a way the pointer or a finger has to be, in pixels. */
const REACH = 12;
const TOUCH_REACH = 22;

/** How far a number is away from its line or area, in pixels. */
const PILL_DISTANCE = 12;
const PILL_HEIGHT = 32;

type PathsPictureProps = {
  camera: string;
  /** The width of the picture by its height. */
  aspect: number;
  /** Changes whenever there should be a new picture. */
  version: number;
  /** Everybody at that time. */
  ways: Way[];
  /** Those who count. */
  chosen: Way[];
  shape: Shape | null;
  onShape: (shape: Shape, isDone: boolean) => void;
  /** How many there were on each side of the line, or in the area altogether. */
  counts: Record<Side, number>;
  total: number;
  side: Side | null;
  onSide: (side: Side | null) => void;
  /** The one that somebody points at, here or in the list. */
  marked: Way | null;
  onMark: (way: Way | null) => void;
  onPlay: (way: Way) => void;
  /** Something to say instead, if there's nobody. */
  message: ReactNode;
};

/** The picture of a camera with everybody's ways on it. */
export default function PathsPicture({
  camera,
  aspect,
  version,
  ways,
  chosen,
  shape,
  onShape,
  counts,
  total,
  side,
  onSide,
  marked,
  onMark,
  onPlay,
  message,
}: PathsPictureProps) {
  const { t } = useTranslation(["views/paths"]);
  const [ref, size] = useSize();
  const [hasPicture, setHasPicture] = useState(true);
  // where somebody points at the marked way
  const [pointer, setPointer] = useState<Place | null>(null);
  const [isTouch, setIsTouch] = useState(false);
  const surface = useRef<HTMLDivElement | null>(null);

  const wayAt = (event: PointerEvent, reach: number): Way | null => {
    const bounds = surface.current!.getBoundingClientRect();
    const place: Place = [
      (event.clientX - bounds.left) / bounds.width,
      (event.clientY - bounds.top) / bounds.height,
    ];
    const way = wayNear(chosen, place, size, reach);
    setPointer(way && place);
    return way;
  };

  const leave = () => {
    setPointer(null);
    onMark(null);
  };

  return (
    <PictureFrame aspect={aspect}>
      <div
        ref={ref}
        className="pointer-events-auto absolute inset-0 overflow-hidden rounded-lg bg-neutral-900 md:rounded-2xl"
      >
        {hasPicture && (
          <img
            className="size-full object-fill"
            src={`${baseUrl}api/${camera}/latest.webp?h=720&version=${version}`}
            alt=""
            draggable={false}
            onError={() => setHasPicture(false)}
          />
        )}
        <div className="absolute inset-0 bg-black/55" />
        {shape && (
          <WaysCanvas
            className="absolute inset-0 size-full opacity-25"
            ways={ways}
            size={size}
          />
        )}
        <WaysCanvas
          className="absolute inset-0 size-full"
          ways={chosen}
          size={size}
        />
        <div
          ref={surface}
          className={cn("absolute inset-0", pointer && "cursor-pointer")}
          role="img"
          aria-label={t("picture.title", { count: chosen.length })}
          onPointerMove={(event) => {
            if (event.pointerType !== "touch" && event.buttons === 0) {
              setIsTouch(false);
              onMark(wayAt(event, REACH));
            }
          }}
          onPointerLeave={(event) => {
            if (event.pointerType !== "touch") {
              leave();
            }
          }}
          onPointerUp={(event) => {
            if (event.pointerType === "touch") {
              setIsTouch(true);
              onMark(wayAt(event, TOUCH_REACH));
            } else if (marked && pointer && event.button === 0) {
              onPlay(marked);
            }
          }}
        />
        {marked && (
          <MarkedWay
            way={marked}
            size={size}
            place={pointer}
            onPlay={isTouch ? () => onPlay(marked) : undefined}
          />
        )}
        {shape && size.width > 0 && (
          <ShapeEditor shape={shape} size={size} onChange={onShape} />
        )}
        {shape?.kind === "line" && size.width > 0 && (
          <SidePills
            line={shape.places}
            size={size}
            counts={counts}
            side={side}
            onSide={onSide}
          />
        )}
        {shape?.kind === "area" && size.width > 0 && (
          <AreaPill area={shape.places} size={size} count={total} />
        )}
        {message && (
          <div
            className={cn(
              "pointer-events-none absolute inset-x-0 flex justify-center px-4 text-sm text-white",
              shape && isLow(shape) ? "top-4" : "bottom-4",
            )}
          >
            <div className="text-pretty rounded-lg bg-black/75 px-3 py-2 text-center">
              {message}
            </div>
          </div>
        )}
      </div>
    </PictureFrame>
  );
}

/** Whether there's more room above a line or an area than below it. */
function isLow({ places }: Shape): boolean {
  const heights = places.map(([, y]) => y);
  return Math.min(...heights) > 1 - Math.max(...heights);
}

type SidePillsProps = {
  line: Line;
  size: Size;
  counts: Record<Side, number>;
  side: Side | null;
  onSide: (side: Side | null) => void;
};

/** How many crossed the line to each side. A click shows only those. */
function SidePills({ line, size, counts, side, onSide }: SidePillsProps) {
  const { t, i18n } = useTranslation(["views/paths"]);
  const directionText = useDirectionText();
  const [[x1, y1], [x2, y2]] = line;

  return (["left", "right"] as const).map((to) => {
    const angle = angleTo(to, line, size.width / size.height);
    const isOff = side !== null && side !== to;
    const count = counts[to].toLocaleString(i18n.language);
    const width = 48 + 8 * count.length;
    // it isn't round, so how far its edge is away depends on the direction
    const distance =
      PILL_DISTANCE +
      (Math.abs(Math.cos(angle)) * width +
        Math.abs(Math.sin(angle)) * PILL_HEIGHT) /
        2;

    return (
      <Pill
        key={to}
        place={[
          ((x1 + x2) / 2) * size.width + Math.cos(angle) * distance,
          ((y1 + y2) / 2) * size.height + Math.sin(angle) * distance,
        ]}
        width={width}
        size={size}
      >
        <button
          className={cn(
            "flex size-full items-center justify-center gap-1 rounded-full text-sm font-medium tabular-nums text-white transition-colors",
            "focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-white",
            side === to ? "bg-selected" : "bg-black/75 hover:bg-black",
            isOff && "text-white/60",
          )}
          aria-pressed={side === to}
          aria-label={t("picture.crossed", {
            count: counts[to],
            direction: directionText(angle),
          })}
          onClick={() => onSide(side === to ? null : to)}
        >
          {count}
          <DirectionArrow angle={angle} />
        </button>
      </Pill>
    );
  });
}

type AreaPillProps = {
  area: Area;
  size: Size;
  count: number;
};

/** How many were in the area, right above it. */
function AreaPill({ area, size, count }: AreaPillProps) {
  const { i18n } = useTranslation();
  const text = count.toLocaleString(i18n.language);
  const x = area.reduce((sum, [x]) => sum + x, 0) / area.length;
  const y = Math.min(...area.map(([, y]) => y));

  return (
    <Pill
      place={[
        x * size.width,
        y * size.height - PILL_HEIGHT / 2 - PILL_DISTANCE,
      ]}
      width={32 + 8 * text.length}
      size={size}
    >
      <span className="flex size-full items-center justify-center rounded-full bg-black/75 text-sm font-medium tabular-nums text-white">
        {text}
      </span>
    </Pill>
  );
}

type PillProps = {
  /** Where its center should be, in pixels. */
  place: Place;
  width: number;
  size: Size;
  children: ReactNode;
};

/** Stays within the picture. */
function Pill({ place: [x, y], width, size, children }: PillProps) {
  const within = (value: number, length: number, room: number) =>
    Math.max(4, Math.min(room - length - 4, value - length / 2));

  return (
    <div
      className="absolute"
      style={{
        left: within(x, width, size.width),
        top: within(y, PILL_HEIGHT, size.height),
        width,
        height: PILL_HEIGHT,
      }}
    >
      {children}
    </div>
  );
}
