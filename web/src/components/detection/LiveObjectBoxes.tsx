import { useEffect, useRef, useState } from "react";
import { useTranslation } from "react-i18next";
import { useTap } from "@/hooks/use-tap";
import { titleOf } from "@/lib/browser-detection/title";
import { ObjectTracker, TrackedObject } from "@/lib/browser-detection/tracker";
import { getSmoothDelay } from "@/lib/smooth-video/smoothVideo";
import { cn } from "@/lib/utils";
import { getIconForLabel } from "@/utils/iconUtil";

type LiveObjectBoxesProps = {
  className?: string;
  tracker: ObjectTracker;
  /** Tiles only hint at what the objects are. */
  isTile: boolean;
  selectedId?: number;
  /** Lets objects be chosen, called with null if the chosen one is tapped. */
  onSelect?: (id: number | null) => void;
};

/** What makes a difference to the look of a box, apart from its place. */
type BoxLook = Pick<
  TrackedObject,
  "id" | "label" | "name" | "isStill" | "eventId"
> & {
  /** Null if there's no room for it. */
  tag: { isInside: boolean; isAtRight: boolean } | null;
};

type Size = { width: number; height: number };
type Rectangle = Size & { left: number; top: number };

const TAG_HEIGHT = 24;
const TINY_WIDTH = 24;

/** Draws a box around the objects in a moving picture, which has the same size. */
export default function LiveObjectBoxes({
  className,
  tracker,
  isTile,
  selectedId,
  onSelect,
}: LiveObjectBoxesProps) {
  const { t } = useTranslation(["views/live"]);
  const layerRef = useRef<HTMLDivElement>(null);
  const boxElements = useRef(new Map<number, HTMLElement>());
  const { onPointerDown, isTap } = useTap();
  const [looks, setLooks] = useState<BoxLook[]>([]);

  // the places change with every frame, which is too often for React
  useEffect(() => {
    const layer = layerRef.current!;
    const size = { width: layer.clientWidth, height: layer.clientHeight };
    const observer = new ResizeObserver(() => {
      size.width = layer.clientWidth;
      size.height = layer.clientHeight;
    });
    observer.observe(layer);
    let shown: BoxLook[] = [];
    let handle = requestAnimationFrame(function draw() {
      handle = requestAnimationFrame(draw);
      // smooth motion is a little behind, and only there where it fills the page
      const delay = isTile ? 0 : getSmoothDelay();
      const objects = tracker.at(tracker.now() - delay);

      if (objects.length === 0 && shown.length === 0) {
        return;
      }

      // only a camera that fills the page can be zoomed, which makes more room
      const sizeOnScreen = isTile ? size : layer.getBoundingClientRect();
      const next = toLooks(objects, sizeOnScreen, isTile, selectedId);

      if (!isSame(shown, next)) {
        shown = next;
        setLooks(next);
      }

      for (const object of objects) {
        const element = boxElements.current.get(object.id);

        if (element) {
          place(element, object);
        }
      }
    });

    return () => {
      cancelAnimationFrame(handle);
      observer.disconnect();
    };
  }, [tracker, isTile, selectedId]);

  return (
    <div
      ref={layerRef}
      className={cn(
        "pointer-events-none absolute inset-0 overflow-hidden [container-type:size]",
        className,
      )}
      role={onSelect ? "group" : undefined}
      aria-label={onSelect ? t("deviceDetection.objects") : undefined}
      aria-hidden={!onSelect}
      data-testid="live-object-boxes"
    >
      {looks.map(({ id, label, name, isStill, eventId, tag }) => {
        const isSelected = id === selectedId;
        const title = titleOf({ label, name });
        const Box = onSelect ? "button" : "div";

        return (
          <Box
            key={id}
            ref={(element: HTMLElement | null) => {
              if (element) {
                boxElements.current.set(id, element);
              } else {
                boxElements.current.delete(id);
              }
            }}
            className={cn(
              "absolute left-0 top-0 opacity-0",
              onSelect && "pointer-events-auto cursor-pointer outline-none",
              isSelected && "z-10",
            )}
            data-label={label}
            data-still={isStill}
            data-saved={eventId !== null}
            {...(onSelect && {
              type: "button" as const,
              "aria-pressed": isSelected,
              "aria-label": title,
              onPointerDown,
              onClick: (event: React.MouseEvent) => {
                event.stopPropagation();

                // the zoomed picture may have been moved
                if (isTap(event)) {
                  onSelect(isSelected ? null : id);
                }
              },
            })}
          >
            <span
              className="object-outline"
              data-still={isStill}
              data-selected={isSelected}
            />
            {tag && (
              <span
                className={cn(
                  "absolute flex items-center gap-1 whitespace-nowrap rounded bg-black/70 px-1.5 py-0.5 text-xs font-medium leading-4 text-white [scale:calc(1/var(--zoom,1))]",
                  tag.isInside ? "top-0 m-1" : "bottom-full mb-1",
                  tag.isAtRight ? "right-0" : "left-0",
                  tag.isInside
                    ? tag.isAtRight
                      ? "origin-top-right"
                      : "origin-top-left"
                    : tag.isAtRight
                      ? "origin-bottom-right"
                      : "origin-bottom-left",
                  isTile && "px-1",
                  isSelected && "bg-selected",
                )}
              >
                {getIconForLabel(label, "object", "size-3 shrink-0 text-white")}
                {!isTile && <span className="smart-capitalize">{title}</span>}
                {!isTile && eventId !== null && (
                  <span
                    className="size-1.5 shrink-0 rounded-full bg-danger"
                    title={t("deviceDetection.saved")}
                  />
                )}
              </span>
            )}
          </Box>
        );
      })}
    </div>
  );
}

function toLooks(
  objects: TrackedObject[],
  size: Size,
  isTile: boolean,
  selectedId: number | undefined,
): BoxLook[] {
  const tags = new Map<number, BoxLook["tag"]>();
  const taken: Rectangle[] = [];
  // a new object doesn't take the tag away from one that was there before, unless it
  // tells more
  const byImportance = [...objects].sort(
    (a, b) =>
      Number(b.id === selectedId) - Number(a.id === selectedId) ||
      Number(b.name !== null) - Number(a.name !== null) ||
      a.id - b.id,
  );

  for (const { id, label, name, isStill, box } of byImportance) {
    const isSelected = id === selectedId;
    // what stands around doesn't have to be labeled, but it's good to know who it is
    const isWorthTelling = !isStill || (name !== null && !isTile);
    const [left, top, right] = [
      box[0] * size.width,
      box[1] * size.height,
      box[2] * size.width,
    ];
    const width = isTile
      ? TAG_HEIGHT
      : 42 + titleOf({ label, name }).length * 7;
    const isInside = top < TAG_HEIGHT;
    const isAtRight = left + width > size.width;
    const place = {
      left: isAtRight ? right - width : left,
      top: isInside ? top : top - TAG_HEIGHT,
      width,
      height: TAG_HEIGHT,
    };

    if (
      isSelected ||
      (isWorthTelling &&
        !(isTile && right - left < TINY_WIDTH) &&
        !taken.some((other) => isOverlapping(place, other)))
    ) {
      tags.set(id, { isInside, isAtRight });
      taken.push(place);
    }
  }

  return objects.map(({ id, label, name, isStill, eventId }) => ({
    id,
    label,
    name,
    isStill,
    eventId,
    tag: tags.get(id) ?? null,
  }));
}

function isOverlapping(a: Rectangle, b: Rectangle): boolean {
  return (
    a.left < b.left + b.width &&
    b.left < a.left + a.width &&
    a.top < b.top + b.height &&
    b.top < a.top + a.height
  );
}

function isSame(a: BoxLook[], b: BoxLook[]): boolean {
  return (
    a.length === b.length &&
    a.every((look, i) => {
      const other = b[i];

      return (
        look.id === other.id &&
        look.label === other.label &&
        look.name === other.name &&
        look.isStill === other.isStill &&
        look.eventId === other.eventId &&
        look.tag?.isInside === other.tag?.isInside &&
        look.tag?.isAtRight === other.tag?.isAtRight
      );
    })
  );
}

function place(element: HTMLElement, { box, presence }: TrackedObject): void {
  const [left, top, right, bottom] = box.map((value) =>
    Math.min(1, Math.max(0, value)),
  );
  const { style } = element;
  style.transform = `translate(${left * 100}cqw, ${top * 100}cqh)`;
  style.width = `${(right - left) * 100}cqw`;
  style.height = `${(bottom - top) * 100}cqh`;
  style.opacity = String(presence);
}
