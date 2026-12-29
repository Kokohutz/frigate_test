import { type PointerEvent, useEffect, useRef, useState } from "react";

type Held = {
  index: number;
  startY: number;
  /** The middles of all rows, as they were at first. */
  middles: number[];
  /** What a row that makes room moves by. */
  step: number;
  /** How far it may go, so that it stays with the others. */
  range: [number, number];
  offset: number;
  target: number;
};

/** How far a row can be pulled beyond the ends of the list, in pixels. */
const SLACK = 16;

/**
 * Lets the rows of a list be dragged to another place.
 *
 * @param onDrop Called if a row ends up in another place
 */
export function useSorting(onDrop: (from: number, to: number) => void) {
  const list = useRef<HTMLUListElement>(null);
  const [held, setHeld] = useState<Held | null>(null);
  const isHeld = held !== null;

  useEffect(() => {
    if (!isHeld) {
      return;
    }

    const cancel = (event: KeyboardEvent) => {
      if (event.key === "Escape") {
        event.stopPropagation();
        setHeld(null);
      }
    };
    window.addEventListener("keydown", cancel, true);
    return () => window.removeEventListener("keydown", cancel, true);
  }, [isHeld]);

  const handleOf = (index: number) => ({
    onPointerDown: (event: PointerEvent<HTMLElement>) => {
      if (event.button !== 0 || !list.current) {
        return;
      }

      event.preventDefault();
      event.currentTarget.setPointerCapture(event.pointerId);
      const boxes = [...list.current.children].map((row) =>
        row.getBoundingClientRect(),
      );
      const gap = boxes.length > 1 ? boxes[1].top - boxes[0].bottom : 0;
      setHeld({
        index,
        startY: event.clientY,
        middles: boxes.map(({ top, height }) => top + height / 2),
        step: boxes[index].height + gap,
        range: [
          boxes[0].top - boxes[index].top - SLACK,
          boxes[boxes.length - 1].bottom - boxes[index].bottom + SLACK,
        ],
        offset: 0,
        target: index,
      });
    },
    onPointerMove: ({ clientY }: PointerEvent<HTMLElement>) =>
      setHeld((held) => {
        if (!held) {
          return null;
        }

        const { index, startY, middles, step, range } = held;
        const offset = Math.min(range[1], Math.max(range[0], clientY - startY));
        const edges = {
          top: middles[index] + offset - step / 2,
          bottom: middles[index] + offset + step / 2,
        };
        // rows have different heights, so it's about whose middle was passed
        const target = middles.filter((middle, other) =>
          other < index
            ? middle < edges.top
            : other > index && middle < edges.bottom,
        ).length;
        return { ...held, offset, target };
      }),
    onPointerUp: () => {
      if (held && held.target !== held.index) {
        onDrop(held.index, held.target);
      }

      setHeld(null);
    },
    onPointerCancel: () => setHeld(null),
  });

  const offsetOf = (index: number): number => {
    if (!held) {
      return 0;
    }

    if (index === held.index) {
      return held.offset;
    }

    if (index > held.index && index <= held.target) {
      return -held.step;
    }

    return index < held.index && index >= held.target ? held.step : 0;
  };

  return {
    list,
    heldIndex: held?.index ?? null,
    /** Where it would end up. */
    targetIndex: held?.target ?? null,
    handleOf,
    offsetOf,
  };
}
