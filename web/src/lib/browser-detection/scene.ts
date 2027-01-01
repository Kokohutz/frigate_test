/** Measures where on the page a picture is, and which part of it is in view. */
import type { ReactZoomPanPinchContext } from "react-zoom-pan-pinch";
import { Box } from "./boxes";
import { Scene, shotAt, visibleBox } from "./follow";
import { isVideo, PictureElement, resolutionOf } from "./pictures";

/** How many pixels of the page a pixel of the picture may cover. */
const MAX_BLUR = 2.5;
const MAX_SCALE = 5;
const MIN_MAX_SCALE = 1.5;

/** Below this, there's nothing to move, and nothing out of view. */
const MIN_ZOOMED_SCALE = 1.02;

/** What moves and magnifies a picture. */
type Zoom = Pick<
  ReactZoomPanPinchContext,
  "wrapperComponent" | "contentComponent" | "transformState"
>;

/** What somebody sees of a picture. */
export type View = {
  /** The part that's in view. */
  box: Box;
  /** How much the picture is magnified. */
  scale: number;
  /** How wide that makes the whole picture on the page, in pixels. */
  width: number;
};

export const isZoomedIn = (scale: number): boolean => scale > MIN_ZOOMED_SCALE;

/** Where something is on the page, in pixels. */
type Rect = Pick<DOMRect, "left" | "top" | "width" | "height">;

/** @returns Where a picture is on the page, null if there's none yet */
function rectOf(element: PictureElement): Rect | null {
  const resolution = resolutionOf(element);
  // rounded numbers would be wrong by several pixels where it's magnified
  const outer = element.getBoundingClientRect();

  if (resolution.width === 0 || outer.width === 0) {
    return null;
  }

  if (!isVideo(element)) {
    return outer;
  }

  // videos keep their shape, whatever the shape of their element
  const size = Math.min(
    outer.width / resolution.width,
    outer.height / resolution.height,
  );
  const width = resolution.width * size;
  const height = resolution.height * size;
  return {
    left: outer.left + (outer.width - width) / 2,
    top: outer.top + (outer.height - height) / 2,
    width,
    height,
  };
}

/** @returns Null if there's no picture in it yet */
export function measureScene(
  { wrapperComponent, contentComponent, transformState }: Zoom,
  element: PictureElement,
): Scene | null {
  const picture = contentComponent?.contains(element) ? rectOf(element) : null;

  if (!picture) {
    return null;
  }

  const { width, height } = wrapperComponent!.getBoundingClientRect();
  const outer = contentComponent!.getBoundingClientRect();
  const { scale } = transformState;
  const size = picture.width / scale / resolutionOf(element).width;

  return {
    view: { width, height },
    picture: {
      left: (picture.left - outer.left) / scale,
      top: (picture.top - outer.top) / scale,
      width: picture.width / scale,
      height: picture.height / scale,
    },
    maxScale: Math.min(MAX_SCALE, Math.max(MIN_MAX_SCALE, MAX_BLUR / size)),
  };
}

/**
 * @param zoom Null if the picture always fills its place
 * @returns The part of the picture that somebody has moved in on, null if they haven't
 */
export function measureCloseView(
  zoom: Zoom | null,
  element: PictureElement,
): Box | null {
  const view =
    zoom && isZoomedIn(zoom.transformState.scale)
      ? measureView(zoom, element)
      : null;
  return view && view.box;
}

/**
 * @param zoom Null if the picture always fills its place
 * @returns Null if there's no picture, or nothing of it in view
 */
export function measureView(
  zoom: Zoom | null,
  element: PictureElement,
): View | null {
  if (!zoom) {
    const picture = rectOf(element);
    return picture && { box: [0, 0, 1, 1], scale: 1, width: picture.width };
  }

  const scene = measureScene(zoom, element);

  if (!scene) {
    return null;
  }

  const { positionX, positionY, scale } = zoom.transformState;
  const place = { x: positionX, y: positionY };
  const box = visibleBox(shotAt(place, scale, scene), scene);

  return box[2] > box[0] && box[3] > box[1]
    ? { box, scale, width: scene.picture.width * scale }
    : null;
}

/**
 * Browsers put elements on whole pixels before they magnify them. Only what a transform
 * does isn't rounded.
 * @returns Where on the page they count these pixels from
 */
function gridOf(
  element: Element,
  zoom: Zoom | null,
): { left: number; top: number } {
  const content = zoom?.contentComponent ?? null;
  const scale = zoom?.transformState.scale ?? 1;
  let { left, top } = content?.getBoundingClientRect() ?? { left: 0, top: 0 };

  for (
    let at: Element | null = element;
    at && at !== content;
    at = at.parentElement
  ) {
    const { transform } = getComputedStyle(at);

    if (transform !== "none") {
      const { e, f } = new DOMMatrix(transform);
      left += e * scale;
      top += f * scale;
    }
  }

  return { left, top };
}

/** Differences that only come from calculating, in pixels. */
const TINY = 0.01;

/** What of a picture is on the screen, for somebody who draws every pixel of it. */
export type Sheet = {
  /** That part of the picture. It may go beyond the edges, by less than a pixel. */
  box: Box;
  /** How many pixels of the screen it covers. */
  width: number;
  height: number;
  /** Lays an element of that size exactly on these pixels. */
  style: { left: string; top: string; transform: string };
};

/**
 * @param zoom Null if nothing magnifies the picture
 * @param holder What the element is in. It moves with the picture
 * @returns Null if there's no picture, or nothing of it in view
 */
export function measureSheet(
  zoom: Zoom | null,
  element: PictureElement,
  holder: HTMLElement,
): Sheet | null {
  const picture = rectOf(element);

  if (!picture) {
    return null;
  }

  const ratio = devicePixelRatio;
  const scale = zoom?.transformState.scale ?? 1;
  const view = zoom?.wrapperComponent?.getBoundingClientRect() ?? picture;
  const grid = gridOf(element, zoom);
  const inner = holder.getBoundingClientRect();
  const innerGrid = gridOf(holder, zoom);

  const along = (side: "left" | "top", length: "width" | "height") => {
    const [start, end] = [picture[side], picture[side] + picture[length]].map(
      (place) => {
        const pixels = ((place - grid[side]) / scale) * ratio;
        return grid[side] + (Math.round(pixels + TINY) / ratio) * scale;
      },
    );
    const first = Math.floor(Math.max(start, view[side]) * ratio + TINY);
    const last = Math.ceil(
      Math.min(end, view[side] + view[length]) * ratio - TINY,
    );

    return {
      from: (first / ratio - start) / (end - start),
      to: (last / ratio - start) / (end - start),
      pixels: last - first,
      corner: `${(innerGrid[side] - inner[side]) / scale}px`,
      move: `${(first / ratio - innerGrid[side]) / scale}px`,
    };
  };
  const x = along("left", "width");
  const y = along("top", "height");

  return x.pixels > 0 && y.pixels > 0
    ? {
        box: [x.from, y.from, x.to, y.to],
        width: x.pixels,
        height: y.pixels,
        style: {
          left: x.corner,
          top: y.corner,
          transform: `translate(${x.move}, ${y.move}) scale(${1 / (ratio * scale)})`,
        },
      }
    : null;
}
