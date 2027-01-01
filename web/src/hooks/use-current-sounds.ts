import { useEffect, useRef, useState } from "react";
import { isEqual } from "lodash";
import { useAudioDetections } from "@/api/ws";
import { serverClock } from "@/lib/auto-view/serverClock";

/** Milliseconds for which a sound stays on the screen after the last news about it. */
const SHOWN = 15_000;
/**
 * Seconds. What could be heard earlier has nothing to do with the picture anymore. That
 * comes up when somebody listens to recordings.
 */
const RECENT = 30;
/**
 * It's only news that a sound goes on if it could be heard so many seconds later than
 * known. Who listens to the recording afterwards just knows its end more exactly.
 */
const LATER = 3;

/**
 * What could be heard at a camera a moment ago, by the names of the sounds.
 *
 * The server keeps them for longer, in case they go on.
 */
export function useCurrentSounds(camera: string): string[] {
  const { payload } = useAudioDetections();
  const [labels, setLabels] = useState<string[]>([]);
  const known = useRef(new Map<string, { heardAt: number; until: number }>());
  const isOpen = useRef(false);

  useEffect(() => {
    if (!payload) {
      return;
    }

    const sounds = payload[camera] ?? {};
    const now = serverClock.now();

    const key = (label: string) => `${camera}/${label}`;

    for (const [label, { last_detection: heardAt }] of Object.entries(sounds)) {
      if (heardAt - (known.current.get(key(label))?.heardAt ?? 0) >= LATER) {
        const age = now - 1000 * heardAt;
        // what was there before the page is only news if it's from just now
        const shown = isOpen.current ? SHOWN : SHOWN - Math.max(0, age);
        const until = age < 1000 * RECENT ? now + shown : 0;
        known.current.set(key(label), { heardAt, until });
      }
    }

    isOpen.current = true;
    let timer: number | undefined;
    const update = () => {
      const times = Object.keys(sounds)
        .map((label) => {
          const until = known.current.get(key(label))?.until ?? 0;
          return [label, until - serverClock.now()] as const;
        })
        .filter(([, time]) => time > 0);
      const names = times.map(([label]) => label).sort();
      setLabels((before) => (isEqual(before, names) ? before : names));

      if (times.length > 0) {
        const soonest = Math.min(...times.map(([, time]) => time));
        timer = window.setTimeout(update, soonest);
      }
    };
    update();

    return () => window.clearTimeout(timer);
  }, [payload, camera]);

  return labels;
}
