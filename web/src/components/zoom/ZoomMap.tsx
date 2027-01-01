import { CSSProperties, useEffect, useRef } from "react";
import { isMobileOnly } from "react-device-detect";
import { useTranslation } from "react-i18next";
import { LuX } from "react-icons/lu";
import type { LiveFollow } from "@/hooks/use-live-follow";
import { useSharpZoom } from "@/hooks/use-sharp-zoom";
import { Box } from "@/lib/browser-detection/boxes";
import {
  DRAWN_EVENT,
  PictureElement,
  resolutionOf,
} from "@/lib/browser-detection/pictures";
import { cn } from "@/lib/utils";

type ZoomMapProps = {
  className?: string;
  follow: LiveFollow;
};

/** Enough for such a small picture, in milliseconds. */
const PICTURE_INTERVAL = 100;

/** The whole picture in small, while only a part of it is in view. */
export default function ZoomMap({ className, follow }: ZoomMapProps) {
  const { picture, isZoomed } = follow;

  return picture && isZoomed ? (
    <SmallPicture className={className} follow={follow} element={picture} />
  ) : null;
}

type SmallPictureProps = ZoomMapProps & {
  /** Shows the picture. */
  element: PictureElement;
};

function SmallPicture({
  className,
  follow: { liveObjects, getView, showAll },
  element,
}: SmallPictureProps) {
  const { t, i18n } = useTranslation(["views/live"]);
  const tracker = liveObjects?.tracker;
  const pictureRef = useRef<HTMLCanvasElement>(null);
  const marksRef = useRef<HTMLCanvasElement>(null);
  const scaleRef = useRef<HTMLSpanElement>(null);
  const { width, height } = resolutionOf(element);

  useEffect(() => {
    const picture = pictureRef.current!.getContext("2d")!;
    const marks = marksRef.current!.getContext("2d")!;
    const label = scaleRef.current!;
    const numbers = new Intl.NumberFormat(i18n.language, {
      minimumFractionDigits: 1,
      maximumFractionDigits: 1,
    });

    for (const { canvas } of [picture, marks]) {
      canvas.width = Math.round(canvas.clientWidth * devicePixelRatio);
      canvas.height = Math.round(canvas.clientHeight * devicePixelRatio);
    }

    let lastPicture = -Infinity;
    const copyPicture = () => {
      const now = performance.now();

      if (now - lastPicture >= PICTURE_INTERVAL) {
        lastPicture = now;
        const { canvas } = picture;
        picture.drawImage(element, 0, 0, canvas.width, canvas.height);
      }
    };

    // a player's canvas may be empty at any other time
    const isCanvas = element instanceof HTMLCanvasElement;
    element.addEventListener(DRAWN_EVENT, copyPicture);

    let handle = requestAnimationFrame(function draw() {
      handle = requestAnimationFrame(draw);

      if (!isCanvas) {
        copyPicture();
      }

      const view = getView(element);

      if (view) {
        label.textContent = `${numbers.format(view.scale)}×`;
        drawMarks(marks, view.box, tracker?.at().map(({ box }) => box) ?? []);
      }
    });

    return () => {
      cancelAnimationFrame(handle);
      element.removeEventListener(DRAWN_EVENT, copyPicture);
    };
  }, [tracker, element, getView, i18n.language]);

  return (
    <div
      className={cn(
        "flex gap-1.5 duration-200 animate-in fade-in motion-reduce:animate-none",
        // below each other, they would cover too much of a phone's picture
        isMobileOnly
          ? "[--width:min(6rem,calc(4rem*var(--aspect)))] short:[--width:min(8rem,calc(5rem*var(--aspect)))]"
          : "flex-col [--width:min(11rem,calc(7rem*var(--aspect)))] short:[--width:min(8rem,calc(5rem*var(--aspect)))] max-md:[--width:min(8rem,calc(5rem*var(--aspect)))]",
        className,
      )}
      style={{ "--aspect": width / height } as CSSProperties}
    >
      <button
        type="button"
        className="relative aspect-[var(--aspect)] w-[--width] shrink-0 overflow-hidden rounded-lg border border-secondary-highlight bg-black shadow-md outline-none focus-visible:ring-2 focus-visible:ring-selected"
        title={t("zoom.showAll")}
        aria-label={t("zoom.showAll")}
        onClick={showAll}
        data-testid="zoom-map"
      >
        <canvas ref={pictureRef} className="absolute inset-0 size-full" />
        <canvas ref={marksRef} className="absolute inset-0 size-full" />
        <span className="absolute right-1 top-1 rounded-full bg-black/60 p-1 text-white">
          <LuX className="size-3.5" />
        </span>
      </button>
      <div className="flex min-h-7 items-center justify-between gap-1 rounded-lg bg-black/70 p-0.5 text-xs text-white">
        <span ref={scaleRef} className="px-1.5 tabular-nums" />
        <SharpToggle />
      </div>
    </div>
  );
}

/** Switches between what the camera sends and what this device makes of it. */
function SharpToggle() {
  const { t } = useTranslation(["views/live"]);
  const { isOn, setIsOn, isOffered } = useSharpZoom();

  return isOffered ? (
    <button
      type="button"
      className={cn(
        // easier to hit than it looks
        "relative flex min-w-0 rounded-md px-2 py-1 outline-none transition-colors duration-150 after:absolute after:-inset-2 focus-visible:ring-2 focus-visible:ring-white motion-reduce:transition-none",
        isOn ? "bg-selected" : "bg-white/15 hover:bg-white/25",
      )}
      title={isOn ? t("zoom.showOriginal") : t("zoom.sharpen")}
      aria-pressed={isOn}
      onClick={() => setIsOn(!isOn)}
    >
      <span className="truncate">{t("zoom.sharper")}</span>
    </button>
  ) : null;
}

/** Show what is in view, and where everything is. */
function drawMarks(
  context: CanvasRenderingContext2D,
  view: Box,
  boxes: Box[],
): void {
  const { width, height } = context.canvas;
  const toRectangle = ([left, top, right, bottom]: Box, line: number) =>
    [
      left * width + line / 2,
      top * height + line / 2,
      (right - left) * width - line,
      (bottom - top) * height - line,
    ] as const;

  context.clearRect(0, 0, width, height);
  context.fillStyle = "rgb(0 0 0 / 0.55)";
  context.beginPath();
  context.rect(0, 0, width, height);
  context.rect(...toRectangle(view, 0));
  context.fill("evenodd");

  context.strokeStyle = "rgb(255 255 255 / 0.75)";
  context.lineWidth = devicePixelRatio;

  for (const box of boxes) {
    context.strokeRect(...toRectangle(box, context.lineWidth));
  }

  context.strokeStyle = "white";
  context.lineWidth = 2 * devicePixelRatio;
  context.strokeRect(...toRectangle(view, context.lineWidth));
}
