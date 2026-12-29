import axios from "axios";
import { throttle } from "lodash";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { getWsTopicValue, subscribeWsTopic, useIsWsConnected } from "@/api/ws";
import {
  readSavedObject,
  SavedObject,
  SavedObjectAnswer,
} from "@/lib/browser-detection/identify";
import { isThere, Way, wayOf } from "@/lib/paths/way";
import { FrigateEvent } from "@/types/ws";

/** How much of the time to ask the server about at once, in seconds. */
const PERIOD = 25 * 3600;

/** Weeks of a busy street would be too much for a phone. */
const MAX_WAYS = 40_000;

/** Somebody who walks is somewhere else several times a second, in milliseconds. */
const UPDATE_INTERVAL = 500;

/**
 * Where objects went on a camera, the oldest first. More time takes several requests,
 * so what's already there comes with a share of how much that is, and with the time
 * since when all of them are there if there are too many.
 *
 * @param after When the time starts, in seconds since 1970
 * @param before When it ends. Until then, new ways come in live.
 */
export function useWays(camera: string, after: number, before: number) {
  // it's kept when the time moves on, as most of it is still the same
  const found = useRef(new Map<string, Way>());
  // without an answer, only those who are there right now would be known
  const hasAnswer = useRef(false);
  const [ways, setWays] = useState<Way[]>([]);
  const [progress, setProgress] = useState(0);
  // it stays earlier than all of the time unless there were too many
  const [since, setSince] = useState(0);
  const [hasFailed, setHasFailed] = useState(false);
  const [attempt, setAttempt] = useState(0);
  const isConnected = useIsWsConnected();
  const wasConnected = useRef(isConnected);

  const retry = useCallback(() => setAttempt((attempt) => attempt + 1), []);

  const add = useCallback((objects: SavedObject[]) => {
    for (const object of objects) {
      const known = found.current.get(object.id);

      // an answer may be older than the news that it has gone
      if (!known || isThere(known.object) || !isThere(object)) {
        found.current.set(object.id, wayOf(object));
      }
    }
  }, []);

  /** Somebody has told who they are. */
  const rename = useCallback((ids: string[], name: string) => {
    for (const id of ids) {
      const known = found.current.get(id);

      if (known) {
        found.current.set(id, {
          ...known,
          object: { ...known.object, name: name || null },
        });
      }
    }

    setWays((ways) =>
      ways.map((way) => found.current.get(way.object.id) ?? way),
    );
  }, []);

  const show = useCallback(
    () =>
      setWays(
        [...found.current.values()].sort(
          (a, b) => a.object.start_time - b.object.start_time,
        ),
      ),
    [],
  );
  const showSoon = useMemo(() => throttle(show, UPDATE_INTERVAL), [show]);

  useEffect(() => () => showSoon.cancel(), [showSoon]);

  useEffect(() => {
    const controller = new AbortController();

    // the time may have changed
    for (const [id, { object }] of found.current) {
      if (object.start_time >= before || object.end_time < after) {
        found.current.delete(id);
      }
    }

    const load = async () => {
      setProgress(0);
      setSince(0);
      setHasFailed(false);

      for (let end = before; end > after; end -= PERIOD) {
        const start = Math.max(after, end - PERIOD);
        const { data } = await axios.get<SavedObjectAnswer[]>(
          `${camera}/objects`,
          { params: { after: start, before: end }, signal: controller.signal },
        );
        add(data.map(readSavedObject));
        hasAnswer.current = true;
        show();

        if (start > after && found.current.size > MAX_WAYS) {
          setSince(start);
          break;
        }

        setProgress((before - start) / (before - after));
      }

      setProgress(1);
    };

    load().catch(() => {
      if (!controller.signal.aborted) {
        setHasFailed(true);
      }
    });

    return () => controller.abort();
  }, [camera, after, before, attempt, add, show]);

  useEffect(
    () =>
      subscribeWsTopic("events", () => {
        const { after: object } = JSON.parse(
          getWsTopicValue("events") as string,
        ) as FrigateEvent;

        if (
          object.camera === camera &&
          object.start_time < before &&
          !object.false_positive &&
          // others aren't saved
          (object.has_clip || object.has_snapshot) &&
          object.path_data?.length
        ) {
          add([
            readSavedObject({
              id: object.id,
              label: object.label,
              name:
                object.sub_label?.[0] ??
                object.recognized_license_plate?.[0] ??
                null,
              start_time: object.start_time,
              end_time: object.end_time,
              path: object.path_data,
              found_by: null,
              unusual: object.unusual ?? null,
            }),
          ]);

          if (hasAnswer.current) {
            showSoon();
          }
        }
      }),
    [camera, before, add, showSoon],
  );

  // nobody told what happened in the meantime
  useEffect(() => {
    if (isConnected && !wasConnected.current && progress > 0) {
      retry();
    }

    wasConnected.current = isConnected;
  }, [isConnected, progress, retry]);

  return { ways, progress, since, hasFailed, retry, rename };
}
