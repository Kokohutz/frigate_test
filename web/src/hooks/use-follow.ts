import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import type { ReactZoomPanPinchRef } from "react-zoom-pan-pinch";
import { LiveObjects } from "@/hooks/use-device-detection";
import { Box } from "@/lib/browser-detection/boxes";
import {
  CameraOperator,
  isWorthFollowing,
  placeOf,
  Scene,
  shotAt,
  visibleBox,
} from "@/lib/browser-detection/follow";
import { PictureElement, resolutionOf } from "@/lib/browser-detection/pictures";

/** The id of an object, or everything that moves. */
export type FollowTarget = number | "all";

/** How many pixels of the page a pixel of the picture may cover. */
const MAX_BLUR = 2.5;
const MAX_SCALE = 5;
const MIN_MAX_SCALE = 1.5;

/** Below this, there's nothing to move, and nothing out of view. */
const MIN_ZOOMED_SCALE = 1.02;

/** A finger that rests on the picture moves a little, too. */
const MAX_TAP_MOVEMENT = 6;
/** The end of a touch is missed if the browser takes it for something else. */
const MAX_TAP_TIME = 3000;

/** How long the way back to the whole picture takes, in milliseconds. */
const RETURN_TIME = 500;

type FollowOptions = {
  /** What this device finds in the picture, null while it doesn't look. */
  liveObjects: LiveObjects | null;
  /** What to keep in view, null for nothing. */
  target: FollowTarget | null;
  /** Someone moves the picture themselves, which has to end the following. */
  onTakeOver: () => void;
};

/** Moves and magnifies the picture in a TransformWrapper, to follow objects. */
export function useFollow({ liveObjects, target, onTakeOver }: FollowOptions) {
  const transformRef = useRef<ReactZoomPanPinchRef>(null);
  /** Whether the picture is where this has moved it. */
  const isInCharge = useRef(false);
  const stop = useRef<() => void>(() => undefined);
  const press = useRef<{ x: number; y: number; time: number } | null>(null);
  const view = useRef<Box>([0, 0, 1, 1]);
  const [isZoomed, setIsZoomed] = useState(false);
  const isFollowing = liveObjects !== null && target !== null;

  useEffect(() => {
    if (!liveObjects || target === null) {
      return;
    }

    const { tracker, element } = liveObjects;
    let operator: CameraOperator | null = null;
    let last = { positionX: NaN, positionY: NaN, scale: NaN };

    let handle = requestAnimationFrame(function draw() {
      handle = requestAnimationFrame(draw);
      const now = performance.now();
      const controls = transformRef.current;
      const scene = controls && measure(controls, element);

      // things are easier to hit if they stay where they are
      if (
        !scene ||
        (press.current && now - press.current.time < MAX_TAP_TIME)
      ) {
        return;
      }

      const { instance } = controls;
      const { positionX, positionY, scale } = instance.transformState;

      if (
        !operator ||
        positionX !== last.positionX ||
        positionY !== last.positionY ||
        scale !== last.scale
      ) {
        // the way back from the last time may not be over yet
        instance.animation = null;
        operator = new CameraOperator(
          shotAt({ x: positionX, y: positionY }, scale, scene),
          prefersCalm(),
        );
      }

      const isAll = target === "all";
      const time = tracker.clock.now();
      const shot = operator.next(
        tracker
          .at(time)
          .filter((object) =>
            isAll ? isWorthFollowing(object, time) : object.id === target,
          ),
        scene,
        now,
        isAll ? undefined : Infinity,
      );
      const { x, y } = placeOf(shot, scene);

      // a view that has come to rest costs nothing
      if (x !== positionX || y !== positionY || shot.scale !== scale) {
        controls.setTransform(x, y, shot.scale, 0);
        isInCharge.current = true;
      }

      const { transformState } = instance;
      last = { ...transformState };
      view.current = visibleBox(shot, scene);
      setIsZoomed(shot.scale > MIN_ZOOMED_SCALE);
    });
    stop.current = () => cancelAnimationFrame(handle);

    return stop.current;
  }, [liveObjects, target]);

  useEffect(() => {
    if (isFollowing) {
      return;
    }

    setIsZoomed(false);

    // if somebody has taken over, the picture stays as they want it
    if (isInCharge.current) {
      isInCharge.current = false;
      transformRef.current?.resetTransform(
        prefersCalm() ? 0 : RETURN_TIME,
        "easeInOutCubic",
      );
    }
  }, [isFollowing]);

  const takeOver = useCallback(() => {
    stop.current();
    isInCharge.current = false;
    onTakeOver();
  }, [onTakeOver]);

  const wrapperProps = useMemo(
    () => ({
      ref: transformRef,
      onZoomStart: takeOver,
      onPanningStart: (_: ReactZoomPanPinchRef, event: PressEvent) => {
        press.current = { ...pressPlace(event), time: performance.now() };
      },
      onPanning: ({ state }: ReactZoomPanPinchRef, event: PressEvent) => {
        const { x, y } = pressPlace(event);
        const start = press.current;

        if (
          start &&
          state.scale > MIN_ZOOMED_SCALE &&
          Math.hypot(x - start.x, y - start.y) > MAX_TAP_MOVEMENT
        ) {
          press.current = null;
          takeOver();
        }
      },
      onPanningStop: () => {
        press.current = null;
      },
      onTransformed: (
        { instance }: ReactZoomPanPinchRef,
        { scale }: { scale: number },
      ) => {
        // keeps lines and labels on the picture at their size
        instance.contentComponent?.style.setProperty("--zoom", String(scale));
      },
    }),
    [takeOver],
  );

  return {
    /** For the TransformWrapper around the picture. */
    wrapperProps,
    /** It has a closer look at something right now. */
    isZoomed,
    /** The part of the picture that is in view. */
    view,
  };
}

type PressEvent = MouseEvent | TouchEvent;

function pressPlace(event: PressEvent): { x: number; y: number } {
  const { clientX, clientY } = "touches" in event ? event.touches[0] : event;
  return { x: clientX, y: clientY };
}

function prefersCalm(): boolean {
  return window.matchMedia("(prefers-reduced-motion: reduce)").matches;
}

function measure(
  { instance }: ReactZoomPanPinchRef,
  element: PictureElement,
): Scene | null {
  const { wrapperComponent, contentComponent, transformState } = instance;
  const resolution = resolutionOf(element);

  if (!contentComponent?.contains(element) || resolution.width === 0) {
    return null;
  }

  // a video keeps its shape, whatever the shape of its element
  const { offsetWidth, offsetHeight } = element;
  const zoom = Math.min(
    offsetWidth / resolution.width,
    offsetHeight / resolution.height,
  );
  const width = resolution.width * zoom;
  const height = resolution.height * zoom;
  const outer = contentComponent.getBoundingClientRect();
  const inner = element.getBoundingClientRect();
  const { scale } = transformState;

  return {
    view: {
      width: wrapperComponent!.clientWidth,
      height: wrapperComponent!.clientHeight,
    },
    picture: {
      left: (inner.left - outer.left) / scale + (offsetWidth - width) / 2,
      top: (inner.top - outer.top) / scale + (offsetHeight - height) / 2,
      width,
      height,
    },
    maxScale: Math.min(MAX_SCALE, Math.max(MIN_MAX_SCALE, MAX_BLUR / zoom)),
  };
}
