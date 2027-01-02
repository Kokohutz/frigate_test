import { useCallback, useEffect, useMemo, useSyncExternalStore } from "react";
import useSWR from "swr";
import {
  useDetectState,
  useFrigateEvents,
  useInitialCameraState,
} from "@/api/ws";
import {
  getDevicePreference,
  getHoldReason,
  HoldReason,
  setDevicePreference,
  subscribeDevicePreference,
} from "@/lib/browser-detection/devicePreference";
import { detectionEngine, EngineState } from "@/lib/browser-detection/engine";
import { LIVE_CLOCK } from "@/lib/browser-detection/clock";
import { CloseUpPlan, withCloseUps } from "@/lib/browser-detection/closeUps";
import { createObjectFilter } from "@/lib/browser-detection/filter";
import { LifeWatch, createPlaceReader } from "@/lib/browser-detection/life";
import { LiveTracks } from "@/lib/browser-detection/liveTracks";
import {
  Moment,
  openPictureFeed,
  PictureElement,
  resolutionOf,
} from "@/lib/browser-detection/pictures";
import { measureCloseView } from "@/lib/browser-detection/scene";
import { serverLink } from "@/lib/browser-detection/serverLink";
import { ObjectTracker, ServerObject } from "@/lib/browser-detection/tracker";
import { LivePeople } from "@/lib/people-recognition/livePeople";
import { LivePlates } from "@/lib/plate-recognition/livePlates";
import { CameraConfig, FrigateConfig } from "@/types/frigateConfig";
import { useIsAdmin } from "./use-is-admin";
import { useZoom } from "./use-zoom";

export type DeviceDetection =
  | EngineState
  /** Turned off by whoever uses this device. */
  | { status: "off" }
  /** Doesn't start on its own, but may be turned on. */
  | { status: "held"; reason: HoldReason };

/** Whether and how this device detects objects itself. */
export function useDeviceDetection() {
  const { data: config } = useSWR<FrigateConfig>("config", {
    revalidateOnFocus: false,
  });
  const engine = useSyncExternalStore(
    detectionEngine.subscribe,
    detectionEngine.getState,
  );
  const preference = useSyncExternalStore(
    subscribeDevicePreference,
    getDevicePreference,
  );
  const holdReason = useSyncExternalStore(
    subscribeDevicePreference,
    getHoldReason,
  );
  const isOffered = config?.browser_detection?.enabled ?? false;

  const detection = useMemo<DeviceDetection>(() => {
    if (!isOffered || engine.status === "unavailable") {
      return { status: "unavailable" };
    }

    if (preference === "off") {
      return { status: "off" };
    }

    if (preference === null && holdReason) {
      return { status: "held", reason: holdReason };
    }

    return engine;
  }, [isOffered, engine, preference, holdReason]);

  const setIsOn = useCallback((isOn: boolean) => {
    setDevicePreference(isOn ? "on" : "off");

    if (!isOn) {
      detectionEngine.stop();
    }
  }, []);

  return {
    detection,
    /** Whether pictures should be handed to this device. */
    isOn: !["unavailable", "off", "held"].includes(detection.status),
    setIsOn,
  };
}

/** What tiles and a camera that fills the page need, in looks per second. */
const TILE_RATE = 8;
const FULL_RATE = 15;
const PHONE_FACTOR = 0.8;

/** Enough to notice that something comes, once there was nothing for a while. */
const QUIET_TILE_RATE = 3;
const QUIET_FULL_RATE = 5;
const QUIET_AFTER = 3000;

/** Following an object goes on with answers that are too unsure to start with. */
const MIN_FOLLOWED_SCORE = 0.3;

/** How often the server hears what is on screen, if this device helps it. */
const REPORT_INTERVAL = 500;
/** Something may look like an object for a moment. */
const MIN_REPORTED_TIME = 1000;

export type LiveObjects = {
  tracker: ObjectTracker;
  element: PictureElement;
  /** Finds out who's there, if the server wants to know that. */
  people?: LivePeople | null;
};

/**
 * Lets this device find the objects in a live picture.
 *
 * @param element Shows the picture, null while there's none
 * @returns What was found, null while this device doesn't detect
 */
export function useLiveObjects(
  camera: CameraConfig,
  element: PictureElement | null,
  isTile: boolean,
): LiveObjects | null {
  const { isOn } = useDeviceDetection();
  const { payload: detectState } = useDetectState(camera.name);
  const isActive = isOn && detectState === "ON" && element !== null;
  const zoom = useZoom();

  const filter = useMemo(() => createObjectFilter(camera), [camera]);
  const guestLabels = useGuestLabels();
  const isRecognizing = useIsRecognizing();
  const isReading = useIsAdmin() && !!camera.plates?.enabled;
  const tracker = useMemo(
    () =>
      isActive
        ? new ObjectTracker(filter.limitsOf, LIVE_CLOCK, guestLabels, true)
        : null,
    [isActive, filter, guestLabels],
  );
  const people = useMemo(
    () => (tracker && isRecognizing ? new LivePeople(tracker) : null),
    [tracker, isRecognizing],
  );
  const plates = useMemo(
    () => (tracker && isReading ? new LivePlates(tracker) : null),
    [tracker, isReading],
  );

  useEffect(() => {
    if (!tracker || !element) {
      return;
    }

    const isPhone = window.matchMedia("(pointer: coarse)").matches;
    const interval =
      1000 / ((isTile ? TILE_RATE : FULL_RATE) * (isPhone ? PHONE_FACTOR : 1));
    const quietInterval = 1000 / (isTile ? QUIET_TILE_RATE : QUIET_FULL_RATE);
    const feed = openPictureFeed(element, interval, detectionEngine.wake);
    const life = new LifeWatch(tracker, createPlaceReader());
    const closeUpPlan = new CloseUpPlan(
      tracker,
      () => resolutionOf(element),
      () => measureCloseView(zoom, element),
    );
    const tracks = new LiveTracks(camera.name);
    people?.start();
    plates?.start();
    let lastBusy = performance.now();
    let moment: Moment | null = null;
    const remove = detectionEngine.add({
      kind: "live",
      get interval() {
        return performance.now() - lastBusy < QUIET_AFTER
          ? interval
          : quietInterval;
      },
      minScore: MIN_FOLLOWED_SCORE,
      chooseCloseUps: (model, count) => closeUpPlan.choose(model, count),
      partInView: (model) => closeUpPlan.partInView(model),
      get wantsCopy() {
        return tracks.wantsCopy;
      },
      take: async () => {
        const picture = await feed.take();

        if (picture) {
          moment = feed.moment;
          life.look(picture);
          await people?.keep(picture);
          await plates?.keep(picture);
        }

        return picture;
      },
      receive: ({ detections, closeUps, isPartial, time, copy }) => {
        const coverage = closeUpPlan.coverageOf(closeUps, isPartial);
        const everything = withCloseUps(detections, closeUps, coverage);
        tracker.update(filter.select(everything), time, coverage);
        tracks.note(moment, tracker.followed(time), copy);
        // a face or a plate may belong to something beside the part that was looked at
        const everybody = isPartial
          ? [...everything, ...tracker.followed(time)]
          : everything;
        people?.look(everybody, time);
        plates?.look(everybody, time);

        if (tracker.isFollowing) {
          lastBusy = performance.now();
        }
      },
    });

    const reporter = window.setInterval(() => {
      const now = performance.now();
      serverLink.report(
        camera.name,
        tracker
          .found(now)
          .filter(({ since }) => now - since >= MIN_REPORTED_TIME),
      );
      tracks.tell();
    }, REPORT_INTERVAL);

    // there are no pictures in a hidden page, and the server shouldn't wait for them
    const endIfHidden = () => {
      if (document.hidden) {
        tracks.end();
      }
    };
    document.addEventListener("visibilitychange", endIfHidden);

    return () => {
      document.removeEventListener("visibilitychange", endIfHidden);
      window.clearInterval(reporter);
      tracks.end();
      remove();
      people?.stop();
      plates?.stop();
      feed.close();
    };
  }, [tracker, people, plates, filter, element, isTile, zoom, camera.name]);

  // a stream with more detail may take over, for example
  useEffect(() => () => tracker?.changeVideo(), [tracker, element]);

  useServerObjects(camera, tracker);

  return useMemo(
    () => tracker && element && { tracker, element, people },
    [tracker, element, people],
  );
}

/** Whether the server wants to know who's there, to tell their names. */
function useIsRecognizing(): boolean {
  const { data: config } = useSWR<FrigateConfig>("config", {
    revalidateOnFocus: false,
  });
  // others may not send it anything
  const isAdmin = useIsAdmin();

  return isAdmin && !!config?.people?.enabled && config.people.name_by_face;
}

/** What is only found by models from the library, which run now and then. */
function useGuestLabels(): ReadonlySet<string> {
  const { data: config } = useSWR<FrigateConfig>("config", {
    revalidateOnFocus: false,
  });

  return useMemo(
    () =>
      new Set(
        Object.values(config?.model_library?.models ?? {})
          .filter(({ enabled }) => enabled)
          .flatMap(({ things }) => things.map(({ label }) => label)),
      ),
    [config],
  );
}

/** Tell the tracker what the server follows on this camera. */
function useServerObjects(camera: CameraConfig, tracker: ObjectTracker | null) {
  const { payload: event } = useFrigateEvents();
  const { payload: state } = useInitialCameraState(camera.name, false);
  const { width, height } = camera.detect;

  const note = useCallback(
    (
      objects: {
        id: string;
        label: string;
        name: string | null;
        start_time?: number;
        frame_time?: number;
        stationary?: boolean;
        box?: number[];
      }[],
      isAll = false,
    ) => {
      const now = performance.now();
      const placed = objects.flatMap<ServerObject>(
        ({ id, label, name, start_time, frame_time, stationary, box }) =>
          box
            ? {
                id,
                label: label.replace("-verified", ""),
                name,
                isStill: stationary,
                seenAt: frame_time && frame_time * 1000,
                since: start_time && now - (Date.now() - start_time * 1000),
                box: [
                  box[0] / width,
                  box[1] / height,
                  box[2] / width,
                  box[3] / height,
                ],
              }
            : [],
      );
      tracker?.noteServerObjects(placed, now, isAll);
    },
    [tracker, width, height],
  );

  useEffect(() => {
    if (event?.after.camera !== camera.name) {
      return;
    }

    if (event.type === "end") {
      tracker?.noteEnd(event.after.id);
    } else {
      const { sub_label, recognized_license_plate } = event.after;
      const [name] = sub_label ?? recognized_license_plate ?? [null];
      note([{ ...event.after, name }]);
    }
  }, [event, camera.name, tracker, note]);

  useEffect(() => {
    if (state?.objects) {
      note(
        state.objects.map((object) => ({
          ...object,
          name: object.sub_label || object.plate || null,
        })),
        true,
      );
    }
  }, [state, note]);
}
