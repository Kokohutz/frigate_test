import { ReactNode, useEffect, useRef, useState } from "react";
import { useTranslation } from "react-i18next";
import { LuX } from "react-icons/lu";
import { Link } from "react-router-dom";
import { Button } from "@/components/ui/button";
import { boxArea } from "@/lib/browser-detection/boxes";
import { PictureElement, resolutionOf } from "@/lib/browser-detection/pictures";
import { ObjectTracker, TrackedObject } from "@/lib/browser-detection/tracker";
import { cn } from "@/lib/utils";
import { getTranslatedLabel } from "@/utils/i18n";

type LiveObjectCardProps = {
  className?: string;
  tracker: ObjectTracker;
  /** Shows the live picture that the object is in. */
  element: PictureElement;
  objectId: number;
  /** Leave as much of the picture free as possible. */
  isCompact?: boolean;
  /** More buttons. */
  children?: ReactNode;
  onClose: () => void;
};

/** Something may hide an object for a moment. */
const GONE_AFTER = 1000;
/** How long to keep telling about an object that has left the picture. */
const KEEP_GONE = 4000;

/** What's around the object is shown as well, as a share of its size. */
const CLOSE_UP_MARGIN = 0.2;

/** A close-up of one object in a live picture, with what's known about it. */
export default function LiveObjectCard({
  className,
  tracker,
  element,
  objectId,
  isCompact = false,
  children,
  onClose,
}: LiveObjectCardProps) {
  const { t } = useTranslation(["views/live"]);
  const canvasRef = useRef<HTMLCanvasElement>(null);
  const [object, setObject] = useState<TrackedObject | null>(null);
  const [isGone, setIsGone] = useState(false);
  const [seconds, setSeconds] = useState(0);

  useEffect(() => {
    let lastSeen = performance.now();
    let lastUpdate = 0;
    let best: { worth: number; picture: ImageData } | null = null;
    let handle = requestAnimationFrame(function draw(now) {
      handle = requestAnimationFrame(draw);
      const found = tracker.at(now).find(({ id }) => id === objectId);

      const context = canvasRef.current?.getContext("2d", {
        willReadFrequently: true,
      });

      if (found) {
        lastSeen = now;
      }

      if (context && found) {
        drawCloseUp(context, element, found);
      } else if (context && best) {
        context.putImageData(best.picture, 0, 0);
      }

      // more often would only make the numbers hard to read
      if (now - lastUpdate >= 500) {
        lastUpdate = now;
        setIsGone(now - lastSeen > GONE_AFTER);

        if (found) {
          setObject(found);
          setSeconds(Math.round((now - found.since) / 1000));
          const worth = found.score * boxArea(found.box) * found.presence;

          if (context && worth > (best?.worth ?? 0)) {
            const { width, height } = context.canvas;
            const picture = context.getImageData(0, 0, width, height);
            best = { worth, picture };
          }
        }
      }

      if (now - lastSeen > KEEP_GONE) {
        onClose();
      }
    });

    return () => cancelAnimationFrame(handle);
  }, [tracker, element, objectId, onClose]);

  const status = isGone
    ? t("deviceDetection.object.gone")
    : t("deviceDetection.object.seen", {
        percent: Math.round((object?.score ?? 0) * 100),
        time: formatTime(seconds),
      });
  const closeButton = (
    <Button
      className="-mr-1 size-8 shrink-0 rounded-full p-0"
      variant="ghost"
      aria-label={t("button.close", { ns: "common" })}
      onClick={onClose}
    >
      <LuX className="size-4" />
    </Button>
  );

  if (isCompact) {
    return (
      <section
        className={cn(
          "flex items-center gap-2 rounded-xl border border-secondary-highlight bg-background_alt py-1.5 pl-3 pr-2 text-sm shadow-md",
          className,
        )}
        aria-label={t("deviceDetection.object.label")}
        data-testid="live-object-card"
      >
        <div className="min-w-0 flex-1">
          <h3 className="truncate font-medium text-primary smart-capitalize">
            {object && getTranslatedLabel(object.label)}
          </h3>
          <p className="truncate text-xs tabular-nums text-muted-foreground">
            {object && status}
          </p>
        </div>
        {children}
        {closeButton}
      </section>
    );
  }

  return (
    <section
      className={cn(
        "flex flex-col gap-3 rounded-xl border border-secondary-highlight bg-background_alt p-3 text-sm shadow-md short:max-w-72 short:gap-2 short:p-2 short:text-xs",
        className,
      )}
      aria-label={t("deviceDetection.object.label")}
      data-testid="live-object-card"
    >
      <div className="flex gap-3">
        <canvas
          ref={canvasRef}
          className={cn(
            "size-20 shrink-0 rounded-lg bg-black transition-opacity short:size-14",
            isGone && "opacity-60",
          )}
          width={160}
          height={160}
        />
        <div className="flex min-w-0 flex-1 flex-col justify-center gap-0.5">
          <h3 className="truncate text-base font-medium text-primary smart-capitalize short:text-sm">
            {object && getTranslatedLabel(object.label)}
          </h3>
          {object && (
            <p className="tabular-nums text-muted-foreground">{status}</p>
          )}
          {object && (
            <p className="flex items-center gap-1.5 text-muted-foreground">
              <span
                className={cn(
                  "size-1.5 shrink-0 rounded-full",
                  object.eventId ? "bg-danger" : "bg-muted-foreground/50",
                )}
              />
              {object.eventId
                ? t("deviceDetection.object.saved")
                : t("deviceDetection.object.notSaved")}
            </p>
          )}
        </div>
        <div className="-mt-1">{closeButton}</div>
      </div>
      <div className="flex gap-2 *:flex-1">
        {children}
        {object?.eventId && (
          <Button size="sm" asChild>
            <Link to={`/explore?event_id=${object.eventId}`}>
              {t("deviceDetection.object.open")}
            </Link>
          </Button>
        )}
      </div>
    </section>
  );
}

function formatTime(seconds: number): string {
  const minutes = Math.floor(seconds / 60);
  return minutes > 0
    ? `${minutes}:${String(seconds % 60).padStart(2, "0")} min`
    : `${seconds} s`;
}

/** Draw the square around an object, like object-fit: cover would do it. */
function drawCloseUp(
  context: CanvasRenderingContext2D,
  element: PictureElement,
  { box: [left, top, right, bottom] }: TrackedObject,
): void {
  const { width, height } = resolutionOf(element);
  const size = Math.min(
    Math.max((right - left) * width, (bottom - top) * height) *
      (1 + 2 * CLOSE_UP_MARGIN),
    width,
    height,
  );
  const x = ((left + right) / 2) * width - size / 2;
  const y = ((top + bottom) / 2) * height - size / 2;

  if (size > 0) {
    context.drawImage(
      element,
      Math.min(width - size, Math.max(0, x)),
      Math.min(height - size, Math.max(0, y)),
      size,
      size,
      0,
      0,
      context.canvas.width,
      context.canvas.height,
    );
  }
}
