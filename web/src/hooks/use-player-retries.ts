import { useCallback, useEffect, useRef } from "react";

/**
 * After this time a camera gets another chance to play the best way it can, in
 * milliseconds. The time doubles as long as that fails.
 */
const RETRY_TIME = 60_000;
const MAX_RETRY_TIME = 3_600_000;

/** The next chance of a camera that couldn't be played. */
type Retry = {
  failedAt: number;
  delay: number;
  timer: ReturnType<typeof setTimeout>;
};

/**
 * Gives cameras that had to be played in a worse way another chance. It may only have
 * been the network, and nobody reloads a screen at the wall.
 *
 * @param onRetry Lets a camera play the best way it can again
 * @returns Has to be called whenever a camera couldn't be played like that
 */
export function usePlayerRetries(onRetry: (camera: string) => void) {
  const retries = useRef(new Map<string, Retry>());
  const latestRetry = useRef(onRetry);

  useEffect(() => {
    latestRetry.current = onRetry;
  }, [onRetry]);

  useEffect(() => {
    const planned = retries.current;
    return () => planned.forEach(({ timer }) => clearTimeout(timer));
  }, []);

  return useCallback((camera: string) => {
    const now = performance.now();
    const last = retries.current.get(camera);
    clearTimeout(last?.timer);
    // it has worked for a while if this one comes much later than the last retry
    const delay =
      last && now - last.failedAt < last.delay * 2
        ? Math.min(last.delay * 2, MAX_RETRY_TIME)
        : RETRY_TIME;
    const timer = setTimeout(() => latestRetry.current(camera), delay);
    retries.current.set(camera, { failedAt: now, delay, timer });
  }, []);
}
