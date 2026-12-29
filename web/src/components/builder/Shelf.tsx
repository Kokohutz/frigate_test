import {
  type MouseEvent,
  type PointerEvent,
  useEffect,
  useRef,
  useState,
} from "react";
import { createPortal } from "react-dom";
import { useTranslation } from "react-i18next";
import { LuCheck } from "react-icons/lu";
import { BLOCK_GROUPS, type BlockKind } from "@/lib/builder/blocks";
import { type DropTarget, findTarget, setDrag } from "@/lib/builder/drag";
import { cn } from "@/lib/utils";
import BlockIcon from "./BlockIcon";

/** How far the pointer has to move until it's more than a click, in pixels. */
const MIN_DISTANCE = 7;
/** What's dragged stays visible above a finger. */
const FINGER_OFFSET = 70;

export type BlockTrouble = "avx" | "model";

type ShelfProps = {
  used: ReadonlySet<BlockKind>;
  troubles: Partial<Record<BlockKind, BlockTrouble>>;
  onPress: (kind: BlockKind) => void;
  /** @param target Null if it was dropped somewhere else */
  onDrop: (kind: BlockKind, target: DropTarget | null) => void;
  onTrouble: (trouble: BlockTrouble) => void;
};

/** All blocks, to be dragged onto a camera or pressed. */
export default function Shelf({
  used,
  troubles,
  onPress,
  onDrop,
  onTrouble,
}: ShelfProps) {
  const { t } = useTranslation(["views/builder"]);
  const [dragged, setDragged] = useState<BlockKind | null>(null);
  const ghost = useRef<HTMLDivElement>(null);
  const drag = useRef<{
    kind: BlockKind;
    from: [number, number];
    at: [number, number];
    isTouch: boolean;
    hasMoved: boolean;
  } | null>(null);
  // the click that comes after a drag means nothing
  const skipsClick = useRef(false);

  const placeGhost = () => {
    if (ghost.current && drag.current) {
      const { at, isTouch } = drag.current;
      const y = at[1] - (isTouch ? FINGER_OFFSET : 24);
      ghost.current.style.transform = `translate(${at[0] - 60}px, ${y}px)`;
    }
  };

  const end = () => {
    drag.current = null;
    setDragged(null);
    setDrag(null);
  };

  // it has just appeared, or the page is left while something is dragged
  useEffect(placeGhost, [dragged]);
  useEffect(() => () => setDrag(null), []);

  useEffect(() => {
    if (!dragged) {
      return;
    }

    const cancel = (event: KeyboardEvent) => {
      if (event.key === "Escape") {
        event.stopPropagation();
        end();
      }
    };
    window.addEventListener("keydown", cancel, true);
    return () => window.removeEventListener("keydown", cancel, true);
  }, [dragged]);

  const handlers = (kind: BlockKind) => ({
    onPointerDown: (event: PointerEvent<HTMLButtonElement>) => {
      skipsClick.current = false;

      if (event.button === 0) {
        event.currentTarget.setPointerCapture(event.pointerId);
        drag.current = {
          kind,
          from: [event.clientX, event.clientY],
          at: [event.clientX, event.clientY],
          isTouch: event.pointerType === "touch",
          hasMoved: false,
        };
      }
    },
    onPointerMove: ({ clientX, clientY }: PointerEvent) => {
      const now = drag.current;

      if (!now) {
        return;
      }

      now.at = [clientX, clientY];

      if (!now.hasMoved) {
        const distance = Math.hypot(
          clientX - now.from[0],
          clientY - now.from[1],
        );

        if (distance < MIN_DISTANCE) {
          return;
        }

        now.hasMoved = true;
        skipsClick.current = true;
        const trouble = troubles[kind];

        if (trouble) {
          end();
          onTrouble(trouble);
          return;
        }

        setDragged(kind);
      }

      placeGhost();
      setDrag({ kind, target: findTarget(clientX, clientY) });
    },
    onPointerUp: ({ clientX, clientY }: PointerEvent) => {
      const hasMoved = drag.current?.hasMoved;
      end();

      if (hasMoved) {
        onDrop(kind, findTarget(clientX, clientY));
      }
    },
    onPointerCancel: end,
    onClick: (event: MouseEvent) => {
      // with the keyboard, no pointer was there before
      if (skipsClick.current && event.detail > 0) {
        skipsClick.current = false;
        return;
      }

      const trouble = troubles[kind];

      if (trouble) {
        onTrouble(trouble);
      } else {
        onPress(kind);
      }
    },
  });

  return (
    <div
      role="group"
      aria-label={t("shelf.title")}
      className={cn(
        "z-30 flex gap-2",
        // a row at the bottom of phones, where a thumb gets to
        "scrollbar-container sticky bottom-0 -mx-2 overflow-x-auto border-t border-secondary bg-background p-2",
        "[@container_(min-width:640px)]:static [@container_(min-width:640px)]:mx-0 [@container_(min-width:640px)]:flex-col [@container_(min-width:640px)]:gap-4 [@container_(min-width:640px)]:overflow-visible [@container_(min-width:640px)]:border-0 [@container_(min-width:640px)]:p-0",
      )}
    >
      {BLOCK_GROUPS.map(({ key, kinds }) => (
        <div
          key={key}
          role="group"
          aria-label={t(`group.${key}`)}
          className="flex shrink-0 gap-2 [@container_(min-width:640px)]:flex-col [@container_(min-width:640px)]:gap-1.5"
        >
          <h3 className="hidden text-sm font-medium text-muted-foreground [@container_(min-width:640px)]:block">
            {t(`group.${key}`)}
          </h3>
          {kinds.map((kind) => {
            const trouble = troubles[kind];
            const isUsed = used.has(kind);

            return (
              <button
                key={kind}
                type="button"
                aria-disabled={!!trouble}
                {...handlers(kind)}
                className={cn(
                  "flex min-h-11 shrink-0 select-none items-center gap-2.5 whitespace-nowrap rounded-lg border border-secondary-highlight px-3 text-left text-sm font-medium transition-colors",
                  "touch-pan-x [@container_(min-width:640px)]:w-full [@container_(min-width:640px)]:touch-pan-y",
                  "focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-selected",
                  isUsed ? "bg-transparent" : "bg-secondary",
                  trouble
                    ? "cursor-default text-muted-foreground"
                    : "cursor-grab hover:border-selected active:cursor-grabbing",
                )}
              >
                <BlockIcon kind={kind} />
                <span className="min-w-0 flex-1 [@container_(min-width:640px)]:whitespace-normal">
                  {t(`block.${kind}`)}
                  {trouble && (
                    <span className="block text-xs font-normal">
                      {t(`cant.${trouble}`)}
                    </span>
                  )}
                </span>
                {isUsed && (
                  <LuCheck
                    aria-label={t("shelf.isUsed")}
                    className="size-4 shrink-0 text-success"
                  />
                )}
              </button>
            );
          })}
        </div>
      ))}
      {dragged &&
        createPortal(
          <div
            ref={ghost}
            aria-hidden
            className="pointer-events-none fixed left-0 top-0 z-[100]"
          >
            <div className="flex min-h-11 -rotate-2 items-center gap-2.5 rounded-lg border border-selected bg-background px-3 text-sm font-medium shadow-lg">
              <BlockIcon kind={dragged} />
              {t(`block.${dragged}`)}
            </div>
          </div>,
          document.body,
        )}
    </div>
  );
}
