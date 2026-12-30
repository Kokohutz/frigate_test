import { useCallback, useEffect, useRef, useState } from "react";
import { baseUrl } from "@/api/baseUrl";
import { readLines } from "@/utils/readLines";

/** In decibels: what's quieter than this isn't more than the noise of a microphone. */
export const ALMOST_SILENT = -60;

export type SoundVerdict =
  "sound" | "almost_silent" | "none" | "unreachable" | "busy";

type Line = { level?: number; state?: "done" | "none" | "unreachable" };

/** Listens to a camera for some seconds, and tells how loud it is. */
export function useSoundCheck(camera: string) {
  const [isListening, setIsListening] = useState(false);
  const [level, setLevel] = useState<number | null>(null);
  const [loudest, setLoudest] = useState<number | null>(null);
  const [verdict, setVerdict] = useState<SoundVerdict | null>(null);
  const stopping = useRef<AbortController | null>(null);

  useEffect(() => () => stopping.current?.abort(), [camera]);

  const start = useCallback(async () => {
    const { signal } = (stopping.current = new AbortController());
    let highest = -Infinity;
    let end: SoundVerdict = "unreachable";
    setIsListening(true);
    setLevel(null);
    setLoudest(null);
    setVerdict(null);

    try {
      const response = await fetch(`${baseUrl}api/${camera}/sound`, { signal });

      if (response.status === 429) {
        end = "busy";
      } else if (response.ok && response.body) {
        for await (const line of readLines<Line>(response.body)) {
          if (line.level !== undefined) {
            highest = Math.max(highest, line.level);
            setLevel(line.level);
            setLoudest(highest);
          } else if (line.state === "done") {
            end = highest > ALMOST_SILENT ? "sound" : "almost_silent";
          } else if (line.state) {
            end = line.state;
          }
        }
      }
    } catch {
      // the connection was lost, or somebody has closed this
    }

    if (!signal.aborted) {
      setIsListening(false);
      setVerdict(end);
    }
  }, [camera]);

  return { isListening, level, loudest, verdict, start };
}
