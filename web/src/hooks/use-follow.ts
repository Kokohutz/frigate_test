import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import type { ReactZoomPanPinchRef } from "react-zoom-pan-pinch";
import { LiveObjects } from "@/hooks/use-device-detection";
import {
  CameraOperator,
  isWorthFollowing,
  placeOf,
  shotAt,
} from "@/lib/browser-detection/follow";
import type { PictureElement } from "@/lib/browser-detection/pictures";
import {
  isZoomedIn,
  measureCloseView,
  measureScene,
  measureView,
} from "@/lib/browser-detection/scene";

/** The id of an object, or everything that moves. */
export type FollowTarget = number | "all";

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

/**
 * Moves and magnifies the picture in a TransformWrapper to follow objects, and knows what's
 * in view, whoever moves it.
 */
export function useFollow({ liveObjects, target, onTakeOver }: FollowOptions) {
  const transformRef = useRef<ReactZoomPanPinchRef>(null);
  /** Whether the picture is where this has moved it. */
  const isInCharge = useRef(false);
  const stop = useRef<() => void>(() => undefined);
  const press = useRef<{ x: number; y: number; time: number } | null>(null);
  const viewListeners = useRef(new Set<() => void>());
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
      const scene = controls && measureScene(controls.instance, element);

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

      last = { ...instance.transformState };
    });
    stop.current = () => cancelAnimationFrame(handle);

    return stop.current;
  }, [liveObjects, target]);

  const showWhole = useCallback(() => {
    isInCharge.current = false;
    const controls = transformRef.current;

    if (controls) {
      // whatever still moves the picture would stop the way back with its last frame
      controls.instance.animation = null;
      requestAnimationFrame(() =>
        controls.resetTransform(
          prefersCalm() ? 0 : RETURN_TIME,
          "easeInOutCubic",
        ),
      );
    }
  }, []);

  useEffect(() => {
    // if somebody has taken over, the picture stays as they want it
    if (!isFollowing && isInCharge.current) {
      showWhole();
    }
  }, [isFollowing, showWhole]);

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
          isZoomedIn(state.scale) &&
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
        setIsZoomed(isZoomedIn(scale));
        viewListeners.current.forEach((listener) => listener());
      },
    }),
    [takeOver],
  );

  const getView = useCallback((picture: PictureElement) => {
    const controls = transformRef.current;
    return controls && measureView(controls.instance, picture);
  }, []);

  const getCloseView = useCallback(
    (picture: PictureElement) =>
      measureCloseView(transformRef.current?.instance ?? null, picture),
    [],
  );

  /** Call back whenever the picture moves. */
  const subscribeView = useCallback((listener: () => void) => {
    const listeners = viewListeners.current;
    listeners.add(listener);
    return () => listeners.delete(listener);
  }, []);

  return {
    /** For the TransformWrapper around the picture. */
    wrapperProps,
    /** Only a part of the picture is in view right now. */
    isZoomed,
    /** Tells which one, null if there's no picture. */
    getView,
    /** The same, but null if it's all of it. */
    getCloseView,
    subscribeView,
    /** Back to the whole picture. */
    showWhole,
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
