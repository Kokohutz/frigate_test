import axios from "axios";
import { useCallback, useEffect, useState } from "react";
import type { LibraryFinding } from "@/lib/model-library/decode";
import type { LibraryModelId } from "@/lib/model-library/protocol";
import { libraryRunner } from "@/lib/model-library/runner";

/** What to look at: what a camera sees now, or a picture of the user's own. */
export type TrialSource = { camera: string } | { file: File };

export type LibraryTrial = {
  /** The address of the picture that these were found in. */
  picture: string;
  findings: LibraryFinding[];
  runTime: number;
  device: "gpu" | "cpu";
};

export type TrialProblem = {
  kind: "unfit" | "picture";
  message: string;
};

/** Everything that could be of interest. How sure it has to be is decided later. */
const MIN_SCORE = 0.1;
const PAUSE = 700;
const PAUSE_AFTER_PROBLEM = 3000;

/**
 * Lets a model look at what a camera sees, again and again, on this device.
 *
 * @param source Has to be the same object as long as it doesn't change
 */
export function useLibraryTrial(
  { id, version }: LibraryModelId,
  source: TrialSource | null,
) {
  const [trial, setTrial] = useState<LibraryTrial | null>(null);
  const [problem, setProblem] = useState<TrialProblem | null>(null);
  const [attempt, setAttempt] = useState(0);

  useEffect(() => {
    if (!source) {
      return;
    }

    const model = { id, version };
    const controller = new AbortController();
    const { signal } = controller;
    let shown: string | null = null;
    let timer: number | undefined;
    setTrial(null);
    setProblem(null);

    const pause = (time: number) =>
      new Promise<void>((resolve) => {
        timer = window.setTimeout(resolve, time);
      });

    const look = async (): Promise<number> => {
      const picture =
        "file" in source
          ? source.file
          : await axios
              .get<Blob>(`${source.camera}/latest.jpg`, {
                params: { quality: 90, cache: Date.now() },
                responseType: "blob",
                signal,
              })
              .then(({ data }) => data);
      const answer = await libraryRunner.look({
        model,
        picture,
        minScore: MIN_SCORE,
        useGpu: true,
      });

      if (signal.aborted) {
        return 0;
      }

      if (answer.type !== "found") {
        setProblem({
          kind: answer.type === "unfit" ? "unfit" : "picture",
          message: answer.message,
        });
        return answer.type === "unfit" ? Infinity : PAUSE_AFTER_PROBLEM;
      }

      const former = shown;
      shown = URL.createObjectURL(picture);
      setProblem(null);
      setTrial({ ...answer, picture: shown });

      if (former) {
        // the browser may still be showing it
        window.setTimeout(() => URL.revokeObjectURL(former), 1000);
      }

      return PAUSE;
    };

    const run = async () => {
      while (!signal.aborted) {
        const wait = document.hidden
          ? PAUSE
          : await look().catch(() => {
              if (!signal.aborted) {
                setProblem({ kind: "picture", message: "" });
              }
              return PAUSE_AFTER_PROBLEM;
            });

        if (wait === Infinity || "file" in source) {
          return;
        }

        await pause(wait);
      }
    };

    void run();

    return () => {
      controller.abort();
      window.clearTimeout(timer);

      if (shown) {
        URL.revokeObjectURL(shown);
      }
    };
  }, [id, version, source, attempt]);

  const retry = useCallback(() => {
    libraryRunner.forgive({ id, version });
    setAttempt((attempt) => attempt + 1);
  }, [id, version]);

  return { trial, problem, retry };
}
