import { useEffect, useRef, useState } from "react";
import { useTranslation } from "react-i18next";
import { LuPlay } from "react-icons/lu";
import { baseUrl } from "@/api/baseUrl";
import { useTimeText } from "@/hooks/use-time-text";
import { titleOf } from "@/lib/auto-view/title";
import { drawWay, Size } from "@/lib/paths/draw";
import { Place, Way } from "@/lib/paths/way";
import { cn } from "@/lib/utils";

const MAX_SCALE = 2;

/** So a picture isn't asked for whenever the pointer moves across a way. */
const PICTURE_DELAY = 120;

/** The size of the caption and its distance from the pointer, in pixels. */
const CAPTION_WIDTH = 224;
const CAPTION_HEIGHT = 64;
const BUTTON_WIDTH = 48;
const DISTANCE = 14;

type MarkedWayProps = {
  way: Way;
  size: Size;
  /** Where to tell who it is, in shares of the picture. */
  place: Place | null;
  /** Somebody has to tap it, as there's no pointer that points at it. */
  onPlay?: () => void;
};

/** Draws one of the ways on top of all the others, and tells whose it is. */
export default function MarkedWay({
  way,
  size,
  place,
  onPlay,
}: MarkedWayProps) {
  const canvas = useRef<HTMLCanvasElement | null>(null);

  useEffect(() => {
    const context = canvas.current?.getContext("2d");

    if (context) {
      const scale = Math.min(MAX_SCALE, window.devicePixelRatio);
      context.canvas.width = Math.round(size.width * scale);
      context.canvas.height = Math.round(size.height * scale);
      context.scale(scale, scale);
      drawWay(context, way, size);
    }
  }, [way, size]);

  return (
    <>
      <canvas
        ref={canvas}
        className="pointer-events-none absolute inset-0 size-full"
        aria-hidden
      />
      {place && <Caption way={way} size={size} place={place} onPlay={onPlay} />}
    </>
  );
}

type CaptionProps = Omit<MarkedWayProps, "place"> & { place: Place };

function Caption({ way, size, place, onPlay }: CaptionProps) {
  const { t } = useTranslation(["views/paths"]);
  const timeText = useTimeText();
  const { id, label, name, start_time } = way.object;
  const x = place[0] * size.width;
  const y = place[1] * size.height;
  const width = CAPTION_WIDTH + (onPlay ? BUTTON_WIDTH : 0);
  const isLeft = x + DISTANCE + width > size.width;
  const isAbove = y - DISTANCE - CAPTION_HEIGHT > 0;
  const time = `${timeText(start_time, "day")}, ${timeText(start_time, "second")}`;

  return (
    <div
      className={cn(
        "absolute flex items-center gap-2 rounded-lg bg-black/80 p-2 text-white",
        !onPlay && "pointer-events-none",
      )}
      style={{
        width,
        height: CAPTION_HEIGHT,
        left: Math.max(0, isLeft ? x - DISTANCE - width : x + DISTANCE),
        top: isAbove ? y - DISTANCE - CAPTION_HEIGHT : y + DISTANCE,
      }}
    >
      <Picture key={id} id={id} />
      <span className="min-w-0 flex-1">
        <span className="block truncate text-sm font-medium smart-capitalize">
          {titleOf({ kind: "object", label, name })}
        </span>
        <span className="block truncate text-xs tabular-nums text-white/80">
          {time}
        </span>
      </span>
      {onPlay && (
        <button
          className="flex size-10 shrink-0 items-center justify-center rounded-md bg-white/15 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-white"
          aria-label={t("picture.play")}
          onClick={onPlay}
        >
          <LuPlay className="size-5" />
        </button>
      )}
    </div>
  );
}

function Picture({ id }: { id: string }) {
  const [isWanted, setIsWanted] = useState(false);

  useEffect(() => {
    const timer = window.setTimeout(() => setIsWanted(true), PICTURE_DELAY);
    return () => window.clearTimeout(timer);
  }, []);

  return (
    <span className="size-12 shrink-0 overflow-hidden rounded-md bg-white/10">
      {isWanted && (
        <img
          className="size-full object-cover"
          src={`${baseUrl}api/events/${id}/thumbnail.webp`}
          alt=""
        />
      )}
    </span>
  );
}
