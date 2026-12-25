import { CSSProperties, RefObject, useEffect, useRef } from "react";
import { useTranslation } from "react-i18next";
import { LuX } from "react-icons/lu";
import { LiveObjects } from "@/hooks/use-device-detection";
import { Box } from "@/lib/browser-detection/boxes";
import { resolutionOf } from "@/lib/browser-detection/pictures";
import { cn } from "@/lib/utils";

type FollowMapProps = {
  className?: string;
  liveObjects: LiveObjects;
  /** The part of the picture that is in view. */
  view: RefObject<Box>;
  onClose: () => void;
};

/** Enough for such a small picture, in milliseconds. */
const PICTURE_INTERVAL = 100;

/** The whole live picture in small, while only a part of it is in view. */
export default function FollowMap({
  className,
  liveObjects: { tracker, element },
  view,
  onClose,
}: FollowMapProps) {
  const { t } = useTranslation(["views/live"]);
  const pictureRef = useRef<HTMLCanvasElement>(null);
  const marksRef = useRef<HTMLCanvasElement>(null);
  const { width, height } = resolutionOf(element);

  useEffect(() => {
    const picture = pictureRef.current!.getContext("2d")!;
    const marks = marksRef.current!.getContext("2d")!;

    for (const { canvas } of [picture, marks]) {
      canvas.width = Math.round(canvas.clientWidth * devicePixelRatio);
      canvas.height = Math.round(canvas.clientHeight * devicePixelRatio);
    }

    let lastPicture = -Infinity;
    let handle = requestAnimationFrame(function draw(now) {
      handle = requestAnimationFrame(draw);

      if (now - lastPicture >= PICTURE_INTERVAL) {
        lastPicture = now;
        const { canvas } = picture;
        picture.drawImage(element, 0, 0, canvas.width, canvas.height);
      }

      drawMarks(
        marks,
        view.current!,
        tracker.at(now).map(({ box }) => box),
      );
    });

    return () => cancelAnimationFrame(handle);
  }, [tracker, element, view]);

  return (
    <button
      type="button"
      className={cn(
        "relative aspect-[var(--aspect)] w-[min(11rem,calc(7rem*var(--aspect)))] overflow-hidden rounded-lg border border-secondary-highlight bg-black shadow-md outline-none duration-200 animate-in fade-in focus-visible:ring-2 focus-visible:ring-selected short:w-[min(8rem,calc(5rem*var(--aspect)))] motion-reduce:animate-none max-md:w-[min(8rem,calc(5rem*var(--aspect)))]",
        className,
      )}
      style={{ "--aspect": width / height } as CSSProperties}
      title={t("deviceDetection.follow.stop")}
      aria-label={t("deviceDetection.follow.stop")}
      onClick={onClose}
      data-testid="follow-map"
    >
      <canvas ref={pictureRef} className="absolute inset-0 size-full" />
      <canvas ref={marksRef} className="absolute inset-0 size-full" />
      <span className="absolute right-1 top-1 rounded-full bg-black/60 p-1 text-white">
        <LuX className="size-3.5" />
      </span>
    </button>
  );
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
