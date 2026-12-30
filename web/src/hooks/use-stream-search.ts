import { useCallback, useEffect, useRef, useState } from "react";
import { baseUrl } from "@/api/baseUrl";
import type {
  CameraBrand,
  FoundStream,
  OnvifProbeResponse,
  StreamSearch,
} from "@/types/cameraWizard";
import { readLines } from "@/utils/readLines";

/** What is known about a camera. */
export type StreamWish = {
  host?: string;
  user?: string;
  password?: string;
  make?: CameraBrand;
  /** The whole address of a stream, then nothing else is tried. */
  url?: string;
};

export type SearchStep = "knock" | "onvif" | "measure" | "make" | "guess";

type Line = {
  step?: SearchStep;
  camera?: OnvifProbeResponse;
  make?: CameraBrand | null;
  stream?: FoundStream;
  done?: Pick<StreamSearch, "record" | "detect" | "trouble">;
};

const NOTHING: StreamSearch = { streams: [] };

/**
 * Tries every way to get video from a camera, on the server.
 *
 * @param before What came out the last time, if somebody returns to it
 */
export function useStreamSearch(before?: StreamSearch) {
  const [step, setStep] = useState<SearchStep | null>(null);
  const [search, setSearch] = useState(before ?? NOTHING);
  const stopping = useRef<AbortController | null>(null);

  useEffect(() => () => stopping.current?.abort(), []);

  const start = useCallback(
    async (wish: StreamWish): Promise<StreamSearch | null> => {
      stopping.current?.abort();
      const { signal } = (stopping.current = new AbortController());
      let current: StreamSearch = NOTHING;
      setSearch(current);
      setStep("knock");

      try {
        const response = await fetch(`${baseUrl}api/cameras/streams`, {
          method: "POST",
          headers: { "Content-Type": "application/json", "X-CSRF-TOKEN": "1" },
          body: JSON.stringify(wish),
          signal,
        });

        if (response.ok && response.body) {
          for await (const line of readLines<Line>(response.body)) {
            const { step, camera, make, stream, done } = line;

            if (step) {
              setStep(step);
            }

            current = {
              ...current,
              ...(camera && { camera }),
              ...(make && { make }),
              ...(stream && { streams: [...current.streams, stream] }),
              ...done,
            };
            setSearch(current);
          }
        }
      } catch {
        // the connection was lost, or somebody has closed this
      }

      if (signal.aborted) {
        return null;
      }

      if (!current.record && !current.trouble) {
        current = { ...current, trouble: "lost" };
        setSearch(current);
      }

      setStep(null);
      return current;
    },
    [],
  );

  return { step, search, start };
}
