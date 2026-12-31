import {
  type DragEvent,
  memo,
  type MouseEvent,
  useCallback,
  useRef,
  useState,
} from "react";
import { useTranslation } from "react-i18next";
import { LuCheck } from "react-icons/lu";
import { baseUrl } from "@/api/baseUrl";
import { CameraNameLabel } from "@/components/camera/FriendlyNameLabel";
import { Skeleton } from "@/components/ui/skeleton";
import useContextMenu from "@/hooks/use-contextmenu";
import type { Sighting } from "@/hooks/use-sightings";
import { useTimeText } from "@/hooks/use-time-text";
import { tileIdOf, writeDragged } from "@/lib/people";
import { cn } from "@/lib/utils";
import { getIconForLabel } from "@/utils/iconUtil";

const COLUMNS =
  "grid grid-cols-[repeat(auto-fill,minmax(5.5rem,1fr))] gap-x-2 gap-y-3 sm:grid-cols-[repeat(auto-fill,minmax(8rem,1fr))]";

/** How far before the end the next ones are asked for, in pixels. */
const AHEAD = 800;

type SightingGridProps = {
  /** The newest first. */
  sightings: Sighting[];
  hasMore: boolean;
  onMore: () => void;
  /** Whether it matters which camera it was. */
  hasCameras: boolean;
  /** The one that's shown larger. */
  openedId: string | null;
  /** Without it, they can only be picked. */
  onOpen: ((id: string) => void) | null;
  /** Those that somebody has picked to name them, unless they are just looking. */
  picked: string[] | null;
  /**
   * Pick one, or put it back. Without it, nobody can do that.
   *
   * @param isRange - Whether those between this and the last one are meant, too.
   */
  onPick: ((id: string, isRange: boolean) => void) | null;
  /** Those that have just got another name. */
  leaving: ReadonlySet<string>;
  /** Tells whether pictures are dragged. Without it, nobody can do that. */
  onDrag: ((isDragging: boolean) => void) | null;
};

/** Pictures of when somebody was seen, day by day. */
export default function SightingGrid({
  sightings,
  hasMore,
  onMore,
  hasCameras,
  openedId,
  onOpen,
  picked,
  onPick,
  leaving,
  onDrag,
}: SightingGridProps) {
  const { t } = useTranslation(["views/people"]);
  const timeText = useTimeText();
  const days: { day: string; sightings: Sighting[] }[] = [];

  for (const sighting of sightings) {
    const day = timeText(sighting.start_time, "day");

    if (days.at(-1)?.day !== day) {
      days.push({ day, sightings: [] });
    }

    days.at(-1)!.sightings.push(sighting);
  }

  const end = useCallback(
    (element: Element | null) => {
      if (!element) {
        return;
      }

      const observer = new IntersectionObserver(([{ isIntersecting }]) => {
        if (isIntersecting) {
          onMore();
        }
      });
      observer.observe(element);
      return () => observer.disconnect();
    },
    [onMore],
  );

  // several can be dragged at once, which needs another picture than that of one
  const several = useRef<HTMLDivElement>(null);
  const startDrag = useCallback(
    (event: DragEvent, id: string) => {
      const ids = picked?.includes(id) ? picked : [id];
      writeDragged(event.dataTransfer, ids);

      if (ids.length > 1 && several.current) {
        event.dataTransfer.setDragImage(several.current, 20, 20);
      }

      onDrag?.(true);
    },
    [picked, onDrag],
  );

  return (
    <div
      className="relative flex flex-col gap-4 pb-4"
      role="group"
      aria-label={t("sighting.list")}
    >
      {days.map(({ day, sightings }) => (
        <section key={day}>
          {/* there's a gap below it for the outlines around the pictures */}
          <h4 className="sticky top-0 z-10 mb-1 bg-background py-1 text-sm font-medium text-primary">
            {day}
          </h4>
          <ul className={COLUMNS}>
            {sightings.map((sighting) => (
              <Tile
                key={sighting.id}
                sighting={sighting}
                hasCamera={hasCameras}
                isOpened={sighting.id === openedId}
                isPicked={picked?.includes(sighting.id) ?? null}
                isLeaving={leaving.has(sighting.id)}
                onOpen={onOpen}
                onPick={onPick}
                onDragStart={onDrag && startDrag}
                onDragEnd={onDrag}
              />
            ))}
          </ul>
        </section>
      ))}
      {hasMore && (
        <>
          <SightingSkeleton rows={1} />
          <div
            // it's another one each time, so that it looks again
            key={sightings.length}
            ref={end}
            className="pointer-events-none absolute bottom-0 w-px"
            style={{ height: `min(${AHEAD}px, 100%)` }}
            aria-hidden
          />
        </>
      )}
      {onDrag && (
        // browsers can only drag something that's on the page already
        <div
          ref={several}
          className="fixed -left-96 top-0 rounded-full bg-selected px-4 py-2 text-sm font-medium text-white"
          aria-hidden
        >
          {t("sighting.dragged", { count: picked?.length ?? 1 })}
        </div>
      )}
    </div>
  );
}

/** What's there until the pictures are. */
export function SightingSkeleton({ rows = 3 }: { rows?: number }) {
  return (
    <div className={cn(COLUMNS, "max-h-full overflow-hidden")}>
      {Array.from({ length: rows * 6 }, (_, i) => (
        <Skeleton key={i} className="aspect-square rounded-lg" />
      ))}
    </div>
  );
}

type TileProps = {
  sighting: Sighting;
  hasCamera: boolean;
  isOpened: boolean;
  /** Null unless somebody is picking them. */
  isPicked: boolean | null;
  isLeaving: boolean;
  onOpen: SightingGridProps["onOpen"];
  onPick: SightingGridProps["onPick"];
  onDragStart: ((event: DragEvent, id: string) => void) | null;
  onDragEnd: SightingGridProps["onDrag"];
};

// there can be many of them, and only few change at once
const Tile = memo(function Tile({
  sighting: { id, label, camera, start_time },
  hasCamera,
  isOpened,
  isPicked,
  isLeaving,
  onOpen,
  onPick,
  onDragStart,
  onDragEnd,
}: TileProps) {
  const timeText = useTimeText();
  const [isBroken, setIsBroken] = useState(false);
  const element = useRef<HTMLDivElement>(null);

  // the same as on the other pages: a long press or the right button picks it
  const isHeld = useRef(false);
  const pickByPress = useCallback(() => {
    isHeld.current = true;
    onPick?.(id, false);
  }, [id, onPick]);
  useContextMenu(element, pickByPress);

  const onClick = ({ detail, shiftKey, ctrlKey, metaKey }: MouseEvent) => {
    if (isHeld.current && detail > 0) {
      // it's the same finger, which has gone up now
      isHeld.current = false;
    } else if (onPick && (isPicked !== null || ctrlKey || metaKey)) {
      onPick(id, shiftKey);
    } else {
      onOpen?.(id);
    }
  };

  return (
    <li
      className={cn(
        "transition-[opacity,transform] duration-150 ease-out motion-reduce:transition-none",
        isLeaving && "pointer-events-none scale-95 opacity-0",
      )}
    >
      <div
        ref={element}
        // the same picture may be in a list behind it, which is the one to go back to
        id={onOpen ? tileIdOf(id) : undefined}
        className="scroll-my-12"
        draggable={!!onDragStart}
        onPointerDown={() => (isHeld.current = false)}
        onDragStart={(event) => onDragStart?.(event, id)}
        onDragEnd={() => onDragEnd?.(false)}
      >
        <button
          className="group flex w-full flex-col gap-1 rounded-lg text-left outline-none"
          aria-pressed={isPicked ?? undefined}
          aria-haspopup={isPicked === null ? "dialog" : undefined}
          aria-expanded={isPicked === null ? isOpened : undefined}
          onClick={onClick}
        >
          <span
            className={cn(
              "relative flex aspect-square w-full items-center justify-center overflow-hidden rounded-lg bg-secondary text-secondary-foreground outline outline-0 outline-offset-2 outline-selected transition-[outline-width] duration-150 group-focus-visible:outline-2",
              (isPicked || isOpened) && "outline-2",
            )}
          >
            {isBroken ? (
              getIconForLabel(label, "object", "size-8")
            ) : (
              <img
                className={cn(
                  "size-full object-cover transition-[filter] duration-150",
                  isPicked === null && "group-hover:brightness-110",
                )}
                src={`${baseUrl}api/events/${id}/thumbnail.webp`}
                alt=""
                loading="lazy"
                draggable={false}
                onError={() => setIsBroken(true)}
              />
            )}
            {isPicked !== null && (
              <span
                className={cn(
                  "absolute left-1.5 top-1.5 flex size-6 items-center justify-center rounded-full border-2 border-white shadow-md",
                  isPicked ? "bg-selected text-white" : "bg-black/40",
                )}
                aria-hidden
              >
                {isPicked && <LuCheck className="size-4" />}
              </span>
            )}
          </span>
          <span className="block w-full min-w-0 px-0.5">
            <span className="block truncate text-xs font-medium tabular-nums text-primary">
              {timeText(start_time, "minute")}
            </span>
            {hasCamera && (
              <CameraNameLabel
                className="block cursor-[inherit] truncate text-xs leading-4 text-muted-foreground smart-capitalize"
                camera={camera}
              />
            )}
          </span>
        </button>
      </div>
    </li>
  );
});
