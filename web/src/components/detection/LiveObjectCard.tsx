import { ReactNode, useEffect, useRef, useState } from "react";
import { useTranslation } from "react-i18next";
import { LuX } from "react-icons/lu";
import { Link } from "react-router-dom";
import ActivityIndicator from "@/components/indicators/activity-indicator";
import { Button } from "@/components/ui/button";
import { boxArea } from "@/lib/browser-detection/boxes";
import { PictureElement, resolutionOf } from "@/lib/browser-detection/pictures";
import { titleOf } from "@/lib/browser-detection/title";
import { ObjectTracker, TrackedObject } from "@/lib/browser-detection/tracker";
import { cn } from "@/lib/utils";
import { formatElapsedTime } from "@/utils/dateUtil";

type LiveObjectCardProps = {
  className?: string;
  tracker: ObjectTracker;
  /** Shows the picture that the object is in. */
  element: PictureElement;
  objectId: number;
  /** What's on screen has happened before. */
  isRecording?: boolean;
  /** Saves an object that the server has missed. */
  onSave?: (object: TrackedObject) => Promise<void>;
  /** Leave as much of the picture free as possible. */
  isCompact?: boolean;
  /** More buttons. */
  children?: ReactNode;
  /** What can be told about the object, in a row of its own. */
  more?: (object: TrackedObject) => ReactNode;
  /** Stay, also once the object has left. */
  isKept?: boolean;
  onClose: () => void;
};

/** Something may hide an object for a moment. */
const GONE_AFTER = 1000;
/** How long to keep telling about an object that has left the picture. */
const KEEP_GONE = 4000;

/** What's around the object is shown as well, as a share of its size. */
const CLOSE_UP_MARGIN = 0.2;

/** A close-up of one object in a moving picture, with what's known about it. */
export default function LiveObjectCard({
  className,
  tracker,
  element,
  objectId,
  isRecording = false,
  onSave,
  isCompact = false,
  children,
  more,
  isKept = false,
  onClose,
}: LiveObjectCardProps) {
  const { t } = useTranslation(["views/live"]);
  const canvasRef = useRef<HTMLCanvasElement>(null);
  const [object, setObject] = useState<TrackedObject | null>(null);
  const [isGone, setIsGone] = useState(false);
  const [seconds, setSeconds] = useState(0);
  const [isSaving, setIsSaving] = useState(false);
  const isKeptRef = useRef(isKept);
  isKeptRef.current = isKept;

  useEffect(() => {
    let lastSeen = performance.now();
    let lastUpdate = 0;
    let best: { worth: number; picture: ImageData } | null = null;
    let handle = requestAnimationFrame(function draw(now) {
      handle = requestAnimationFrame(draw);
      const time = tracker.clock.now();
      const found = tracker.at(time).find(({ id }) => id === objectId);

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
          setSeconds(Math.round((time - found.since) / 1000));
          const worth = found.score * boxArea(found.box) * found.presence;

          if (context && worth > (best?.worth ?? 0)) {
            const { width, height } = context.canvas;
            const picture = context.getImageData(0, 0, width, height);
            best = { worth, picture };
          }
        }
      }

      if (now - lastSeen > KEEP_GONE && !isKeptRef.current) {
        onClose();
      }
    });

    return () => cancelAnimationFrame(handle);
  }, [tracker, element, objectId, onClose]);

  const status = isGone
    ? t("deviceDetection.object.gone")
    : t("deviceDetection.object.seen", {
        percent: Math.round((object?.score ?? 0) * 100),
        time: formatElapsedTime(seconds),
      });
  let savedStatus = t("deviceDetection.object.saved");

  if (!object?.eventId) {
    savedStatus = isRecording
      ? t("deviceDetection.object.missed")
      : t("deviceDetection.object.notSaved");
  }

  const savedDot = (
    <span
      className={cn(
        "size-1.5 shrink-0 rounded-full",
        object?.eventId ? "bg-danger" : "bg-muted-foreground/50",
      )}
    />
  );
  const save = () => {
    setIsSaving(true);
    void onSave!(object!).finally(() => setIsSaving(false));
  };
  let action: ReactNode = null;

  if (object?.eventId) {
    action = (
      <Button size="sm" asChild>
        <Link to={`/explore?event_id=${object.eventId}`}>
          {isCompact
            ? t("deviceDetection.object.openShort")
            : t("deviceDetection.object.open")}
        </Link>
      </Button>
    );
  } else if (object && onSave) {
    action = (
      <Button
        size="sm"
        className="gap-2"
        disabled={isSaving}
        title={t("deviceDetection.object.saveHint")}
        onClick={save}
      >
        {isSaving && <ActivityIndicator className="shrink-0" size={16} />}
        {t("button.save", { ns: "common" })}
      </Button>
    );
  }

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
            {object && titleOf(object)}
          </h3>
          <p className="flex items-center gap-1.5 text-xs tabular-nums text-muted-foreground">
            {isRecording && object && (
              <span className="contents" title={savedStatus}>
                {savedDot}
                <span className="sr-only">{savedStatus}</span>
              </span>
            )}
            <span className="truncate">{object && status}</span>
          </p>
        </div>
        {children}
        {isRecording && action}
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
            {object && titleOf(object)}
          </h3>
          {object && (
            <p className="tabular-nums text-muted-foreground">{status}</p>
          )}
          {object && (
            <p className="flex items-center gap-1.5 text-muted-foreground">
              {savedDot}
              {savedStatus}
            </p>
          )}
        </div>
        <div className="-mt-1">{closeButton}</div>
      </div>
      <div className="flex gap-2 *:flex-1">
        {children}
        {action}
      </div>
      {object && more && (
        <div className="-mt-1 flex gap-2 *:flex-1 empty:hidden">
          {more(object)}
        </div>
      )}
    </section>
  );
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
