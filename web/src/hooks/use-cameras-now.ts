import { isEqual } from "lodash";
import { useEffect, useState } from "react";
import {
  getWsTopicValue,
  requestCameraActivityResync,
  subscribeWsTopic,
  useWsUpdate,
} from "@/api/ws";
import { usePageVisible } from "@/hooks/use-page-visible";
import type { CameraConfig } from "@/types/frigateConfig";
import type { FrigateCameraState, FrigateEvent } from "@/types/ws";

/** What goes on in front of a camera, and what becomes of its pictures. */
export type CameraNow = {
  isOn: boolean;
  /** Whether its pictures are searched for objects. */
  isSearched: boolean;
  isRecorded: boolean;
  isMoving: boolean;
  objects: { id: string; label: string; isStill: boolean }[];
};

type Objects = Map<string, CameraNow["objects"][number]>;

/**
 * Tells about many cameras at once what goes on there right now. A camera is only
 * missing in the answer until the first moment is over.
 *
 * @param cameras Has to stay the same as long as nothing about them changes
 */
export function useCamerasNow(
  cameras: CameraConfig[],
): Record<string, CameraNow> {
  const send = useWsUpdate();
  const isVisible = usePageVisible();
  const [state, setState] = useState<Record<string, CameraNow>>({});

  useEffect(() => {
    const seen = new Map<string, Objects>(
      cameras.map(({ name }) => [name, new Map()]),
    );
    // a list of everything can be a little older than the latest news
    const gone = new Set<string>();

    const update = () => {
      const next = Object.fromEntries(
        cameras.map((camera) => [camera.name, look(camera, seen)]),
      );
      setState((last) => (isEqual(last, next) ? last : next));
    };

    const takeList = (name: string) => {
      const list = getWsTopicValue(`camera_activity/${name}`) as
        Partial<FrigateCameraState> | undefined;

      if (list) {
        seen.set(
          name,
          new Map(
            (list.objects ?? [])
              .filter(({ id }) => !gone.has(id))
              .map(({ id, label, stationary }) => [
                id,
                {
                  id,
                  label: label.replace("-verified", ""),
                  isStill: stationary,
                },
              ]),
          ),
        );
        gone.clear();
      }
    };

    const takeNews = () => {
      const news = getWsTopicValue("events");

      if (typeof news !== "string") {
        return;
      }

      const { type, after } = JSON.parse(news) as FrigateEvent;
      const { id, camera, label, stationary } = after;

      if (type === "end") {
        gone.add(id);
        seen.get(camera)?.delete(id);
      } else {
        seen.get(camera)?.set(id, { id, label, isStill: stationary });
      }
    };

    /** @param take What to do before everything is put together again */
    const listen = (topic: string, take?: () => void) =>
      subscribeWsTopic(topic, () => {
        take?.();
        update();
      });

    const unsubscribes = [
      listen("events", takeNews),
      ...cameras.flatMap(({ name }) => [
        listen(`camera_activity/${name}`, () => takeList(name)),
        listen(`${name}/motion`),
        listen(`${name}/enabled/state`),
        listen(`${name}/detect/state`),
        listen(`${name}/recordings/state`),
      ]),
    ];
    update();

    return () => unsubscribes.forEach((unsubscribe) => unsubscribe());
  }, [cameras]);

  useEffect(() => {
    if (isVisible) {
      // what goes on already, also if a phone was asleep in between
      requestCameraActivityResync(() =>
        send({ topic: "onConnect", payload: "", retain: false }),
      );
    }
  }, [cameras, isVisible, send]);

  return state;
}

function look(
  { name, enabled, detect, record }: CameraConfig,
  seen: Map<string, Objects>,
): CameraNow {
  const isOn = isSwitchedOn(`${name}/enabled/state`, enabled);

  return {
    isOn,
    isSearched: isOn && isSwitchedOn(`${name}/detect/state`, detect.enabled),
    isRecorded:
      isOn && isSwitchedOn(`${name}/recordings/state`, record.enabled),
    isMoving:
      isOn &&
      isSwitchedOn(
        `${name}/motion`,
        (
          getWsTopicValue(`camera_activity/${name}`) as
            Partial<FrigateCameraState> | undefined
        )?.motion ?? false,
      ),
    objects: isOn ? [...(seen.get(name)?.values() ?? [])] : [],
  };
}

function isSwitchedOn(topic: string, otherwise: boolean): boolean {
  const value = getWsTopicValue(topic);
  return value ? value === "ON" : otherwise;
}
