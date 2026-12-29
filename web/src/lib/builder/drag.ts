/** What's being dragged from the shelf, and where it is right now. */
import { useSyncExternalStore } from "react";
import type { Place } from "@/lib/paths/way";
import type { BlockKind } from "./blocks";
import type { Scope } from "./cards";

export type DropTarget = {
  scope: Scope;
  /** Where in the picture, null for the tab of a camera. */
  place: Place | null;
};

export type Drag = { kind: BlockKind; target: DropTarget | null };

/** Which elements take a block. */
const CAMERA = "data-drop-camera";
const PICTURE = "data-drop-picture";
const ALL = "*";

/** For everything that a block can be dropped on. */
export function dropProps(scope: Scope, isPicture: boolean) {
  return {
    [CAMERA]: scope ?? ALL,
    ...(isPicture ? { [PICTURE]: "" } : {}),
  };
}

export function findTarget(x: number, y: number): DropTarget | null {
  const element = document.elementFromPoint(x, y)?.closest(`[${CAMERA}]`);

  if (!element) {
    return null;
  }

  const name = element.getAttribute(CAMERA)!;
  const { left, top, width, height } = element.getBoundingClientRect();
  return {
    scope: name === ALL ? null : name,
    place: element.hasAttribute(PICTURE)
      ? [(x - left) / width, (y - top) / height]
      : null,
  };
}

// the pointer moves far more often than the whole page should be drawn

let drag: Drag | null = null;
const listeners = new Set<() => void>();

export function setDrag(next: Drag | null): void {
  drag = next;
  listeners.forEach((listener) => listener());
}

function subscribe(listener: () => void) {
  listeners.add(listener);
  return () => void listeners.delete(listener);
}

export function useDrag(): Drag | null {
  return useSyncExternalStore(subscribe, () => drag);
}
